"""agent-logs：Claude Code session 決策紀錄產生器。

由 Stop、SessionEnd、SessionStart 三個 hook（或手動 CLI）呼叫，把每個 Claude Code
session 的使用者原話、Agent 回覆、使用到的工具、model 版本等資訊，渲染成 Markdown，
寫進所在 git repo 的 ``agent-logs\\<author>\\`` 目錄（正本），並覆蓋一份到 Obsidian
vault 的對應子目錄（副本）。

設計原則：
    - 純腳本、不呼叫 LLM。
    - hook 模式下永遠 ``exit 0``、stderr 保持安靜；只有手動 CLI 模式
      （``--dry-run``、``--transcript``、手動 ``--event sweep``）才會同時輸出到 stderr。
    - 任何例外都吞下並寫進 ``<state_dir>\\agentlog.log``，不得讓呼叫端的 Claude Code
      session 出錯。
    - ``--dry-run`` 完全不寫檔（不建 state、log、鎖、``.installed``）、不派生任何子行程，
      診斷訊息只輸出到 stderr。
    - 路徑型設定（``vault_root``、``vault_copy_dir``、``state_dir``、``projects_dir``）
      必須是絕對路徑，否則整個事件放棄、ERROR 只輸出到 stderr（見 :func:`validate_path_config`）。

已知限制見同目錄 README.md。
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime
import functools
import json
import logging
import logging.handlers
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

_T = TypeVar("_T")

# 與 setup_logging() 設定、main() 往下傳給各事件處理函式的是同一個 logger 物件。
_LOGGER = logging.getLogger("agentlog")

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG: dict[str, object] = {
    "author": "onedream",
    "vault_copy_dir": r"D:\onedream\30-39 Resources\Claude Memory\agent-logs",
    "vault_root": r"D:\onedream",
    "exclude_cwd_prefixes": [],
    "assistant_max_chars": 500,
    "tool_arg_max_chars": 120,
    "title_max_chars": 40,
    "mask_emails": True,
    "mask_private_ips": False,
    "extra_redact_patterns": [],
    "git_stage": False,
    "git_reminder": True,
    "sweep_days": 7,
    "stale_minutes": 10,
    "skip_env": "AGENTLOG_SKIP",
    "utc_offset_hours": 8,
    # G1：state（含 agentlog.log、.installed、.lock）刻意放在任何 git repo 之外。
    # C:\Users\USER\.claude 是 git repo，且 .gitignore 白名單放行 /hooks；放在 hooks\agentlog
    # 底下的話，使用者一旦 git add hooks 就會把 state 與 log 收進版控。
    "state_dir": r"C:\Users\USER\AppData\Local\agentlog\state",
    "projects_dir": r"C:\Users\USER\.claude\projects",
    "max_tools_per_turn": 15,
    "max_trail_items": 10,
    "trail_item_max_chars": 80,
    "lock_timeout_seconds": 5,
    "stale_lock_seconds": 60,
    "skip_entrypoint_prefixes": ["sdk"],
    "public_repo_guard": True,
    "private_remote_allowlist": [],
    "visibility_cache_hours": 24,
    "visibility_timeout_seconds": 3,
}


class AgentLogConfigError(Exception):
    """設定檔存在但內容不是合法 JSON 物件時拋出。"""


@dataclass
class Config:
    """agentlog 執行期設定，由 :func:`load_config` 組出。"""

    author: str = "onedream"
    vault_copy_dir: str = ""
    vault_root: str = ""
    exclude_cwd_prefixes: list[str] = field(default_factory=list)
    assistant_max_chars: int = 500
    tool_arg_max_chars: int = 120
    title_max_chars: int = 40
    mask_emails: bool = True
    mask_private_ips: bool = False
    extra_redact_patterns: list[str] = field(default_factory=list)
    git_stage: bool = False
    git_reminder: bool = True
    sweep_days: int = 7
    stale_minutes: int = 10
    skip_env: str = "AGENTLOG_SKIP"
    utc_offset_hours: float = 8
    state_dir: str = ""
    projects_dir: str = ""
    max_tools_per_turn: int = 15
    max_trail_items: int = 10
    trail_item_max_chars: int = 80
    lock_timeout_seconds: float = 5
    stale_lock_seconds: float = 60
    skip_entrypoint_prefixes: list[str] = field(default_factory=lambda: ["sdk"])
    public_repo_guard: bool = True
    private_remote_allowlist: list[str] = field(default_factory=list)
    visibility_cache_hours: float = 24
    visibility_timeout_seconds: float = 3


_CONFIG_FIELD_NAMES = {f.name for f in dataclasses.fields(Config)}


def _default_config_path() -> Path:
    """回傳隨腳本一起交付的預設設定檔路徑。"""
    return Path(__file__).resolve().with_name("agentlog.json")


def _known_fields(
    data: dict[str, object], names: set[str], skip: tuple[str, ...] = ()
) -> dict[str, object]:
    """只保留 data 中屬於 names（且不在 skip 內）的鍵；舊版留下或多出來的鍵一律略過。"""
    return {k: v for k, v in data.items() if k in names and k not in skip}


def load_config(explicit_path: str | None) -> Config:
    """載入設定檔，缺的鍵一律回退到內建預設值。

    Args:
        explicit_path: ``--config`` 指定的路徑；為 ``None`` 時改用環境變數
            ``AGENTLOG_CONFIG``，兩者都沒有就用腳本旁的 ``agentlog.json``。

    Returns:
        合併後的 :class:`Config`。

    Raises:
        AgentLogConfigError: 設定檔存在但不是合法 JSON 物件時；或明確指定（``--config``
            或 ``AGENTLOG_CONFIG``）的設定檔根本不存在時——這種情況絕不能默默改用內建的
            正式路徑預設值，那會讓測試或自訂設定意外寫進這台機器的真實目錄。
    """
    explicit = explicit_path or os.environ.get("AGENTLOG_CONFIG")
    path = Path(explicit) if explicit else _default_config_path()
    merged: dict[str, object] = dict(_DEFAULT_CONFIG)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AgentLogConfigError(f"{path}: {exc}") from exc
        if not isinstance(data, dict):
            raise AgentLogConfigError(f"{path}: 頂層不是 JSON 物件")
        merged.update(data)
    elif explicit:
        raise AgentLogConfigError(f"{path}: 指定的設定檔不存在")
    _sanitize_visibility_settings(merged)
    return Config(**_known_fields(merged, _CONFIG_FIELD_NAMES))  # type: ignore[arg-type]


def _is_number(value: object) -> bool:
    """是不是真正的數字（``bool`` 雖然是 ``int`` 的子類別，但不算）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _sanitize_visibility_settings(merged: dict[str, object]) -> None:
    """驗證公開 repo 防護的四個設定鍵；型別或範圍不對的值一律退回內建預設值。

    這裡刻意不記 log、不丟例外：設定載入發生在 logging 設定之前，hook 模式又要保持
    stderr 安靜；退回預設（防護開啟、不信任任何主機）是比較安全的方向。
    """
    if not isinstance(merged.get("public_repo_guard"), bool):
        merged["public_repo_guard"] = _DEFAULT_CONFIG["public_repo_guard"]
    allowlist = merged.get("private_remote_allowlist")
    if not isinstance(allowlist, list) or not all(isinstance(item, str) for item in allowlist):
        merged["private_remote_allowlist"] = []
    cache_hours = merged.get("visibility_cache_hours")
    if not _is_number(cache_hours) or cache_hours < 0:  # type: ignore[operator]
        merged["visibility_cache_hours"] = _DEFAULT_CONFIG["visibility_cache_hours"]
    timeout = merged.get("visibility_timeout_seconds")
    if not _is_number(timeout) or timeout <= 0:  # type: ignore[operator]
        merged["visibility_timeout_seconds"] = _DEFAULT_CONFIG["visibility_timeout_seconds"]


_PATH_CONFIG_KEYS: tuple[str, ...] = ("vault_root", "vault_copy_dir", "state_dir", "projects_dir")


def validate_path_config(config: Config) -> list[str]:
    """檢查路徑型設定是否都是絕對路徑（F3，2026-09-26 第 3 輪修正）。

    相對路徑（含空字串：``Path("")`` 就是 ``Path(".")``）一旦流進寫檔流程，會被悄悄接到
    行程目前工作目錄——正是 2026-09-26 兩次隔離事故那一類「錨點退回真實目錄」的問題。
    唯一例外是 ``vault_copy_dir`` 設成空字串：那代表「完全不寫副本」，是合法設定。

    Args:
        config: 已載入的設定。

    Returns:
        不合法項目的 ``鍵=值`` 字串清單；空清單代表路徑型設定全部有效。
    """
    problems: list[str] = []
    for key in _PATH_CONFIG_KEYS:
        value = getattr(config, key)
        if key == "vault_copy_dir" and value == "":
            continue
        if not isinstance(value, str) or not Path(value).is_absolute():
            problems.append(f"{key}={value!r}")
    return problems


# ---------------------------------------------------------------------------
# 遮罩與文字清理
# ---------------------------------------------------------------------------

_REDACT_RULES: list[tuple[re.Pattern[str], str]] = [
    # Bearer 要排在通用鍵值樣式之前：否則「Authorization: Bearer <token>」會先被鍵值樣式
    # 吃掉「Authorization: Bearer」這段（因為 authorization 也是鍵值樣式的關鍵字之一），
    # 讓後面真正的密鑰本體反而漏網。
    (re.compile(r'(?i)bearer\s+[A-Za-z0-9._-]{16,}'), "Bearer <redacted>"),
    (
        re.compile(
            r'(?i)\b(api[_-]?key|token|secret|password|passwd|authorization)\b\s*[:=]\s*\S+'
        ),
        "<redacted>",
    ),
    (re.compile(r'sk-[A-Za-z0-9_-]{16,}'), "<redacted>"),
    (re.compile(r'ghp_[A-Za-z0-9]{20,}'), "<redacted>"),
    (re.compile(r'github_pat_[A-Za-z0-9_]{20,}'), "<redacted>"),
    (re.compile(r'xox[baprs]-[A-Za-z0-9-]+'), "<redacted>"),
    (re.compile(r'AKIA[0-9A-Z]{16}'), "<redacted>"),
    (re.compile(r'eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'), "<redacted>"),
    (re.compile(r'https://discord(?:app)?\.com/api/webhooks/\S+'), "<webhook-redacted>"),
    (re.compile(r'https://hooks\.slack\.com/\S+'), "<webhook-redacted>"),
    (re.compile(r'https://notify-api\.line\.me/\S+'), "<webhook-redacted>"),
]
_EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
_PRIVATE_IP_RE = re.compile(
    r'\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|'
    r'172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2})\b'
)


def redact_text(text: str, config: Config) -> str:
    """把已知的憑證、webhook、email、私有 IP 樣式取代成佔位字串。

    Args:
        text: 待處理的原始文字。
        config: 提供 ``mask_emails``、``mask_private_ips``、``extra_redact_patterns``。

    Returns:
        遮罩後的文字；輸入為空字串時原樣回傳。
    """
    if not text:
        return text
    result = text
    for pattern, repl in _REDACT_RULES:
        result = pattern.sub(repl, result)
    if config.mask_emails:
        result = _EMAIL_RE.sub("<email>", result)
    if config.mask_private_ips:
        result = _PRIVATE_IP_RE.sub("<redacted>", result)
    for index, extra in enumerate(config.extra_redact_patterns):
        try:
            result = re.sub(extra, "<redacted>", result)
        except re.error as exc:
            # G3：只記第幾條與錯誤類型，不記樣式本身（樣式裡可能就是要遮的祕密字面值）。
            _LOGGER.warning(
                "extra_redact_patterns 第 %d 條樣式無效，已略過（%s）", index + 1, type(exc).__name__
            )
    return result


_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
_LOCAL_COMMAND_CAVEAT_RE = re.compile(
    r"<local-command-caveat>.*?</local-command-caveat>", re.DOTALL
)
_PASTED_CONTENT_RE = re.compile(r"<pasted_content\b[^>]*>(.*?)</pasted_content\b[^>]*>", re.DOTALL)


def strip_injected_blocks(text: str) -> str:
    """去掉 Claude Code 注入的 system-reminder／local-command-caveat 區塊。

    ``<pasted_content ...>...</pasted_content ...>`` 只拆標籤、保留內容。

    Args:
        text: 原始（可能含注入區塊的）文字。

    Returns:
        清理後的文字（已 strip 首尾空白）。
    """
    text = _SYSTEM_REMINDER_RE.sub("", text)
    text = _LOCAL_COMMAND_CAVEAT_RE.sub("", text)
    text = _PASTED_CONTENT_RE.sub(lambda m: m.group(1), text)
    return text.strip()


def neutralize_comment_markers(text: str) -> str:
    """中和 HTML 註解標記，避免使用者/Agent 文字偽造出 ``agentlog:begin`` 之類的段落標記。"""
    return text.replace("<!--", "&lt;!--").replace("-->", "--&gt;")


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def strip_ansi_escapes(text: str) -> str:
    """去掉 ANSI CSI 逃逸序列（例如 ``/config`` 等指令 stdout 回顯裡的終端機粗體標記）。"""
    return _ANSI_ESCAPE_RE.sub("", text)


def _balance_fences(text: str) -> str:
    """若文字中的 ``` 個數為奇數（多半是截斷造成），補一個收尾 fence。"""
    if text.count("```") % 2 == 1:
        return text + "\n```"
    return text


_LONG_LOG_MIN_LINES = 80
_FENCE_OPEN_RE = re.compile(r"`{3,}(?=[^`]*$)|~{3,}")
_FENCE_CLOSE_RE = re.compile(r" {0,3}(`{3,}|~{3,})\s*$")
# 縮排、清單或引言裡的圍欄：範圍要看外層結構才知道，單看一行判斷不了
_UNSURE_FENCE_RE = re.compile(
    r"(?: {1,3}|\s*(?:(?:[-*+>]|\d+[.)])\s*)+)(?:`{3,}[^`]*$|~{3,})"
    r"|\s+(?:`{3,}|~{3,})\s*(?:\w+\s*)?$"
)
_LONE_CR_RE = re.compile(r"\r(?!\n)")
_HTML_LINE_RE = re.compile(r"\s*<[a-zA-Z/!?]")
# 這幾種 HTML 區塊遇到空行不會結束，插在裡面的標記會失效
_HTML_RAW_RE = re.compile(
    r"^[ \t>*+\-\d.)]*<(?:(?:pre|script|style|textarea)(?=[\s>]|$)|\?|![a-z\[])",
    re.IGNORECASE | re.MULTILINE,
)
_MARKDOWN_LINE_RE = re.compile(r"\s*([-*+]\s|#{1,6}\s|[|>]|\d+[.)]\s)")


def _wrap_long_log(run: list[str]) -> list[str]:
    """一段連續文字夠長、而且多半不是清單或表格時，前後加上 ``text`` 程式碼區塊標記。"""
    plain = sum(not _MARKDOWN_LINE_RE.match(line) for line in run)
    if len(run) < _LONG_LOG_MIN_LINES or plain <= len(run) * 0.6:
        return run
    return ["```text", *run, "```"]


def _fence_long_logs(text: str) -> str:
    """把貼上的長日誌包成程式碼區塊；上千行連成一段會讓 Obsidian 解析一篇就卡住好幾分鐘。

    只插入標記行，原有的每一行都不改；空行會分段，已經在程式碼區塊裡的內容不動。
    有縮排、清單或引言裡的圍欄、單獨的 ``\\r``（Markdown 也當換行）、到結尾都沒關閉的圍欄、
    HTML 標籤與圍欄之間沒有空行、或有 ``<pre>``、``<script>`` 這類標籤時，整則不包，避免插錯位置弄亂後面的內容。
    """
    out: list[str] = []
    run: list[str] = []
    fence = ""
    if _LONE_CR_RE.search(text) or _HTML_RAW_RE.search(text):
        return text
    for line in text.split("\n"):
        if fence:
            closed = _FENCE_CLOSE_RE.match(line)
            if closed and closed.group(1).startswith(fence):
                fence = ""
            out.append(line)
            continue
        if _UNSURE_FENCE_RE.match(line):
            return text
        opened = _FENCE_OPEN_RE.match(line)
        if not opened and line.strip():
            run.append(line)
            continue
        if opened and any(_HTML_LINE_RE.match(item) for item in run):
            return text
        out += _wrap_long_log(run)
        run = []
        out.append(line)
        fence = opened.group() if opened else ""
    return text if fence else "\n".join(out + _wrap_long_log(run))


def _truncate(text: str, max_chars: int) -> str:
    """超過 max_chars 字就截斷並補「…」；沒超過原樣回傳。"""
    return text if len(text) <= max_chars else text[:max_chars] + "…"


_ILLEGAL_TITLE_CHARS_RE = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]')


def clean_title(raw: str, max_len: int) -> str:
    """清洗主軸事項字串，使其可安全當作 Windows/Obsidian 檔名的一部分。

    去掉 Windows 非法字元與 Obsidian 不友善字元、控制字元；壓縮空白；
    去掉結尾的點與空白；截斷到 ``max_len`` 字；全空則回傳 ``"session"``。

    Args:
        raw: 原始標題字串（例如 ai-title 或使用者第一句話）。
        max_len: 標題部分的最大字元數。

    Returns:
        清洗後的標題；若清洗後為空字串則回傳 ``"session"``。
    """
    # 先壓縮空白（\s 已涵蓋 tab/換行等控制字元），再清掉「非空白」的控制字元與非法符號，
    # 避免 tab/換行被直接刪掉、導致兩個字黏在一起而不是變成一個空格。
    text = re.sub(r"\s+", " ", raw)
    text = _ILLEGAL_TITLE_CHARS_RE.sub("", text)
    text = text.strip().rstrip(". ").strip()[:max_len]
    return text or "session"


def build_filename(date_str: str, cleaned_title: str) -> str:
    """組出 ``YYYY-MM-DD<標題>.md`` 檔名（日期與標題間不加空格）。

    Args:
        date_str: ``YYYY-MM-DD`` 格式的日期字串。
        cleaned_title: 已經過 :func:`clean_title` 清洗的標題。

    Returns:
        完整檔名（不含目錄）。
    """
    return f"{date_str}{cleaned_title}.md"


def render_quoted_block(raw: str, config: Config, max_chars: int | None = None) -> str:
    """把一段文字轉成 Markdown 引用區塊（每行前綴 ``> ``）。

    處理順序：去注入區塊 → 遮罩 → 截斷（若超過 ``max_chars``，補「…（略 N 字）」，N 前後
    各一個半形空格，與工具彙總行的「…另 N 次」一致）→ 中和 HTML 註解標記 → 若因截斷造成
    code fence 不成對，補一個收尾 fence → 長日誌包成程式碼區塊。

    Args:
        raw: 原始文字（使用者逐字或 Agent 回覆）。
        config: 提供遮罩規則。
        max_chars: 上限字數；``None`` 代表不截斷（使用者文字逐字呈現）。

    Returns:
        每行皆以 ``> `` 開頭的多行字串。
    """
    text = redact_text(strip_injected_blocks(raw), config)
    truncated = False
    if max_chars is not None and len(text) > max_chars:
        text = text[:max_chars] + f"…（略 {len(text) - max_chars} 字）"
        truncated = True
    text = neutralize_comment_markers(text)
    if truncated:
        text = _balance_fences(text)
    text = _fence_long_logs(text) or "（空白）"
    return "\n".join(f"> {line}" for line in text.split("\n"))


def summarize_tool_use(name: str, tool_input: dict[str, object], config: Config) -> str:
    """把一次 tool_use 呼叫摘要成一行顯示文字（絕不含 tool_result 內容）。

    計畫書 §3.5：遮罩套用在「工具參數摘要」全體——指令與樣式之外，檔案路徑、``path``、
    skill 名稱、subagent 類型與 model 也一樣先遮罩再輸出。

    Args:
        name: 工具名稱。
        tool_input: tool_use 區塊的 ``input`` 物件。
        config: 提供 ``tool_arg_max_chars`` 與遮罩規則。

    Returns:
        單行摘要文字。
    """
    def plain(value: object) -> str:
        """把值轉成單行並遮罩。"""
        # 先把換行壓成單一空白，確保整個工具摘要一定是一行（例如多行 Bash heredoc），
        # 避免撐爆 Markdown 條列項目的格式；再遮罩。
        return redact_text(re.sub(r"\s*\r?\n\s*", " ", str(value)), config)

    def clip(value: object) -> str:
        """單行化、遮罩後截斷。"""
        return _truncate(plain(value), config.tool_arg_max_chars)

    if name in ("Bash", "PowerShell"):
        return f"{name} `{clip(tool_input.get('command', ''))}`"
    if name in ("Read", "Edit", "Write", "NotebookEdit"):
        return f"{name} {plain(tool_input.get('file_path', ''))}"
    if name in ("Glob", "Grep"):
        pattern = clip(tool_input.get("pattern", ""))
        path = plain(tool_input.get("path") or "")
        extra = f" path={path}" if path else ""
        return f"{name} `{pattern}`{extra}"
    if name == "Agent":
        subagent_type = plain(tool_input.get("subagent_type") or "")
        model = plain(tool_input.get("model") or "")
        description = clip(tool_input.get("description", ""))
        head = "/".join(p for p in (subagent_type, model) if p)
        return f"Agent {head}「{description}」" if head else f"Agent「{description}」"
    if name == "Skill":
        return f"Skill {plain(tool_input.get('skill', ''))}"
    if name in ("WebFetch", "WebSearch"):
        target = tool_input.get("url") or tool_input.get("query") or ""
        return f"{name} {clip(target)}"
    return name


def render_tools_lines(tools: list[ToolCall], config: Config) -> list[str]:
    """把一輪的工具呼叫清單渲染成條列文字，超過上限就彙總成一行。

    工具摘要渲染在 session 的 begin/end 標記之間，要先中和 HTML 註解標記：例如 Grep
    ``<!-- agentlog:begin`` 這個樣式本身，就會被下次合併誤認成另一個 session 區塊。

    Args:
        tools: 該輪的完整工具呼叫清單。
        config: 提供 ``max_tools_per_turn``。

    Returns:
        每個元素是一行 ``- 工具：...`` 或彙總行。
    """
    limit = config.max_tools_per_turn
    lines = [f"- 工具：{neutralize_comment_markers(t.summary)}" for t in tools[:limit]]
    overflow = tools[limit:]
    if overflow:
        counts: dict[str, int] = {}  # dict 保留插入順序：依第一次出現的順序列出
        for t in overflow:
            counts[t.name] = counts.get(t.name, 0) + 1
        parts = "、".join(f"{name}×{count}" for name, count in counts.items())
        lines.append(f"- …另 {len(overflow)} 次（{parts}）")
    return lines


# ---------------------------------------------------------------------------
# 時間
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    """回傳目前 UTC 時間的 ISO 8601 字串。"""
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _parse_iso(ts: str | None) -> datetime.datetime | None:
    """解析 ISO 8601 時間字串（含尾綴 ``Z``），失敗回傳 ``None``。"""
    if not ts:
        return None
    try:
        dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _to_local(ts: str | None, offset_hours: float) -> datetime.datetime | None:
    """把 ISO 時間字串轉成固定位移的本地時區時間（不依賴 zoneinfo）。"""
    dt = _parse_iso(ts)
    if dt is None:
        return None
    return dt.astimezone(datetime.timezone(datetime.timedelta(hours=offset_hours)))


def _format_hhmm(ts: str | None, offset_hours: float) -> str:
    """格式化成 ``HH:MM``；失敗回傳 ``--:--``。"""
    local = _to_local(ts, offset_hours)
    return local.strftime("%H:%M") if local else "--:--"


def _format_date(ts: str | None, offset_hours: float) -> str:
    """格式化成 ``YYYY-MM-DD``；失敗回傳 ``0000-00-00``。"""
    local = _to_local(ts, offset_hours)
    return local.strftime("%Y-%m-%d") if local else "0000-00-00"


def _format_duration(total_ms: int) -> str:
    """把毫秒數格式化成「N 時 N 分」／「N 分 N 秒」／「N 秒」。"""
    total_seconds = total_ms // 1000
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 時 {minutes} 分"
    if minutes:
        return f"{minutes} 分 {seconds} 秒"
    return f"{seconds} 秒"


def _parse_since(value: str, offset_hours: float) -> datetime.datetime | None:
    """把 ``--since YYYY-MM-DD``（視為本地時區當日 00:00）轉成 UTC 時間。"""
    try:
        date_part = datetime.date.fromisoformat(value)
    except ValueError:
        return None
    local_tz = datetime.timezone(datetime.timedelta(hours=offset_hours))
    local_midnight = datetime.datetime.combine(date_part, datetime.time.min, tzinfo=local_tz)
    return local_midnight.astimezone(datetime.timezone.utc)


# ---------------------------------------------------------------------------
# 資料結構
# ---------------------------------------------------------------------------


@dataclass
class ToolCall:
    """單次工具呼叫的顯示用摘要。"""

    name: str = ""
    summary: str = ""


@dataclass
class AgentText:
    """一則 assistant 回覆文字，附上原始時間戳記。"""

    ts: str = ""
    text: str = ""


@dataclass
class Turn:
    """時間軸上的一個區塊：真正的一輪對話，或一個不計入輪數的獨立事件。

    ``kind`` 決定渲染方式與是否計入輪數（R1、R3，2026-09-26 送驗前規格修正）：

    - ``"turn"``：真人輸入，計入輪數，渲染「使用者」＋「Agent」雙區塊。
    - ``"command"``：slash 指令（含配對到的 local-command-stdout），渲染成獨立的
      「#### HH:MM 指令」區塊，不計入輪數。
    - ``"event"``：不屬於任何真人輸入的獨立事件（api_error、自動續行、context 壓縮、
      informational、終端輸出），渲染成獨立的「#### HH:MM 事件」區塊，同樣不計入輪數。
    - ``"bash"``：使用者用 ``!`` 前綴執行的終端指令（含配對到的 bash-stdout/stderr），
      渲染成獨立的「#### HH:MM 終端指令」區塊，同樣不計入輪數（B1，2026-09-27）。

    B4（2026-09-27）：assistant 輸出一律歸到時間軸上最近的區塊（見 :func:`_current_block`），
    所以獨立區塊之後若有 assistant 回覆，也會接一個自己的 Agent 區塊。
    """

    kind: str = "turn"
    t_user: str = ""
    user_text: str = ""
    interrupted: bool = False
    agent_texts: list[AgentText] = field(default_factory=list)
    tools: list[ToolCall] = field(default_factory=list)
    provisional_text: str | None = None


@dataclass
class SessionState:
    """單一 session 的完整持久化狀態，對應 ``state\\<session_id>.json``。

    G2（2026-09-26 第 3 輪追加）：所有內容欄位（使用者文字、Agent 文字、暫代結論、工具
    參數摘要、自動回顧、事件文字、ai-title、標題）在放進這個物件之前就已經過
    :func:`redact_text`，所以 state 檔永遠不存未遮罩的原值。
    """

    session_id: str
    tool: str = "claude-code"
    tool_version: str = ""
    transcript_path: str = ""
    cwd: str = ""
    routing_anchor_cwd: str = ""
    is_repo: bool = False
    project: str = ""
    repo_root: str = ""
    remote: str = ""
    # 公開 repo 防護：每個 session 只判定一次（verdict 為空字串代表還沒判定，例如升級前建立的
    # session）；primary_skip_reason 是「這次事件正本被略過」的原因代碼，沒略過時為空字串。
    visibility_verdict: str = ""
    visibility_reason: str = ""
    primary_skip_reason: str = ""
    git_branch: str = ""
    log_path: str = ""
    copy_path: str = ""
    offset: int = 0
    started_at: str = ""
    last_seen_at: str = ""
    ended: bool = False
    end_reason: str = ""
    outcome: str = "⏳ 進行中"
    title: str = ""
    title_source: str = ""
    renamed: bool = False
    last_ai_title: str = ""
    pending_command_turn: int | None = None
    pending_bash_turn: int | None = None
    # B2(a)：這個 session 出現過帶 origin 欄位的 user 行之後，沒有 origin 的 user 行一律不是真人。
    seen_origin: bool = False
    models: list[str] = field(default_factory=list)
    efforts: list[str] = field(default_factory=list)
    entrypoints: list[str] = field(default_factory=list)
    permission_modes: list[str] = field(default_factory=list)
    tool_counts: dict[str, int] = field(default_factory=dict)
    agent_subagent_counts: dict[str, int] = field(default_factory=dict)
    turn_duration_ms_total: int = 0
    away_summary: str = ""
    turns: list[Turn] = field(default_factory=list)


_SESSION_STATE_FIELD_NAMES = {f.name for f in dataclasses.fields(SessionState)}
_TURN_FIELD_NAMES = {f.name for f in dataclasses.fields(Turn)}
_TOOLCALL_FIELD_NAMES = {f.name for f in dataclasses.fields(ToolCall)}
_AGENTTEXT_FIELD_NAMES = {f.name for f in dataclasses.fields(AgentText)}


def new_state(session_id: str, transcript_path: Path, cwd: Path | None) -> SessionState:
    """建立一個全新（尚未有任何內容）的 :class:`SessionState`。

    R9：``cwd`` 為 ``None``（這次事件呼叫端根本沒有 cwd 資訊）時，``state.cwd``
    保持空字串，絕不塞進 ``"."`` 之類會被後續路由誤判成「有 cwd」的佔位字串。
    """
    return SessionState(
        session_id=session_id,
        transcript_path=str(transcript_path),
        cwd=str(cwd) if cwd is not None else "",
    )


def _state_from_dict(data: dict[str, object]) -> SessionState:
    """從 JSON 還原的 dict 重建 :class:`SessionState`（含巢狀的 Turn/ToolCall/AgentText）。"""
    base = _known_fields(data, _SESSION_STATE_FIELD_NAMES, skip=("turns",))
    state = SessionState(**base)  # type: ignore[arg-type]
    for turn_data in data.get("turns", []):  # type: ignore[union-attr]
        turn = Turn(**_known_fields(turn_data, _TURN_FIELD_NAMES, skip=("tools", "agent_texts")))
        turn.tools = [
            ToolCall(**_known_fields(t, _TOOLCALL_FIELD_NAMES)) for t in turn_data.get("tools", [])
        ]
        turn.agent_texts = [
            AgentText(**_known_fields(a, _AGENTTEXT_FIELD_NAMES))
            for a in turn_data.get("agent_texts", [])
        ]
        state.turns.append(turn)
    return state


_SESSION_ID_FORMAT = re.compile(r"[0-9A-Za-z][0-9A-Za-z_-]{7,63}")


def _is_valid_session_id(session_id: str) -> bool:
    """H2：session_id 會拿來組 state 路徑、嵌進 begin/end 標記與 frontmatter，只接受
    ``^[0-9A-Za-z][0-9A-Za-z_-]{7,63}$``（涵蓋 UUID）；``..\\``、``/``、``-->`` 一律不合格。"""
    return bool(_SESSION_ID_FORMAT.fullmatch(session_id))


def _check_session_id(session_id: str, event: str, logger: logging.Logger) -> bool:
    """session_id 不合格式時記 ERROR（G3：只記長度，不記原值）並回傳 ``False``。"""
    if _is_valid_session_id(session_id):
        return True
    logger.error("session_id 格式不符，略過本次事件（event=%s，長度 %d）", event, len(session_id))
    return False


def _state_path(session_id: str, config: Config) -> Path:
    """回傳 session 狀態檔的路徑 ``<state_dir>\\<session_id>.json``。

    各事件入口已先擋掉不合格式的 session_id（H2）；這裡再擋一次，因為正式環境的寫入層
    只擋相對路徑，擋不住 ``..\\`` 這種把 state 寫到 state_dir 之外的值。
    """
    if not _is_valid_session_id(session_id):
        raise ValueError("session_id 格式不符")
    return Path(config.state_dir) / f"{session_id}.json"


def save_state(state: SessionState, config: Config) -> None:
    """把 :class:`SessionState` 原子性地寫入 state_dir（先寫暫存檔再 ``os.replace``）。"""
    path = _state_path(state.session_id, config)
    if not guard_write_path(path):
        return
    Path(config.state_dir).mkdir(parents=True, exist_ok=True)
    _write_then_replace(path, json.dumps(dataclasses.asdict(state), ensure_ascii=False, indent=2))


def load_state(session_id: str, config: Config) -> SessionState | None:
    """讀取既有的 state 檔；不存在或損毀都回傳 ``None``（視為全新 session）。

    Raises:
        OSError: 檔案存在但讀不到（被占用）。當成全新 session 會丟掉已記錄的進度與結局。
    """
    path = _state_path(session_id, config)
    if not path.exists():
        return None
    try:
        data = json.loads(_retry_when_busy(functools.partial(path.read_text, encoding="utf-8")))
    except json.JSONDecodeError as exc:
        _LOGGER.warning("state 檔損毀，視為全新 session：%s（%s）", path, type(exc).__name__)
        return None
    if not isinstance(data, dict):  # H1：非物件 JSON（[1]、"x"、123）比照損毀處理
        _LOGGER.warning("state 檔不是 JSON 物件，視為全新 session：%s（%s）", path, type(data).__name__)
        return None
    try:
        return _state_from_dict(data)
    except (TypeError, AttributeError) as exc:
        _LOGGER.warning("state 結構不符，視為全新 session：%s（%s）", path, type(exc).__name__)
        return None


# ---------------------------------------------------------------------------
# transcript 讀取與行分類
# ---------------------------------------------------------------------------


def read_new_lines(path: Path, offset: int) -> tuple[list[str], int]:
    """從 byte offset 讀到檔尾，回傳完整行清單與新 offset（尾行未寫完就不推進）。

    Args:
        path: transcript 檔路徑。
        offset: 上次處理到的 byte 位置。

    Returns:
        ``(完整行清單, 新 offset)``。
    """
    with path.open("rb") as f:
        f.seek(offset)
        data = f.read()
    # 只處理到最後一個換行為止：尾行還沒寫完（沒有換行）就留到下次再讀。
    end = data.rfind(b"\n") + 1
    if end == 0:
        return [], offset
    text = data[:end].decode("utf-8", errors="replace")
    return [ln for ln in text.split("\n") if ln != ""], offset + end


def _extract_text(content: object) -> str:
    """從 ``message.content``（字串或區塊陣列）抽出純文字（只取 type=="text" 的區塊）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        return "".join(parts)
    return ""


def _has_block_of_type(content: object, block_type: str) -> bool:
    """content 是否為含至少一個指定 ``type`` 區塊的陣列。"""
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == block_type for b in content
    )


def _has_agent_output(turn: Turn) -> bool:
    """這個區塊底下有沒有任何 assistant 輸出（文字、工具、暫代結論）或中斷標記。"""
    return bool(turn.agent_texts or turn.tools or turn.provisional_text or turn.interrupted)


def _current_block(state: SessionState) -> Turn:
    """回傳 assistant 輸出目前該歸屬的區塊：時間軸上最後一個區塊；還沒有就先建一個佔位輪次。

    B4（2026-09-27）：獨立區塊（終端指令、終端輸出、slash 指令、API 錯誤等）之後、下一則
    真人輸入之前的 assistant 文字與工具呼叫，歸到最近的那個區塊，渲染成緊接在它後面的
    Agent 區塊，整份紀錄的區塊順序因此與 transcript 的時間順序一致。
    """
    if not state.turns:
        state.turns.append(Turn(kind="turn"))
    return state.turns[-1]


def _append_turn(state: SessionState, turn: Turn) -> None:
    """把區塊依處理順序附加到 ``state.turns``；第一個區塊的時間同時記成 ``started_at``。"""
    state.turns.append(turn)
    if not state.started_at:
        state.started_at = turn.t_user


def _append_event_block(state: SessionState, ts: str, text: str, config: Config) -> None:
    """把一個不屬於任何真人輸入的獨立事件（api_error、自動續行、context 壓縮、
    informational）依時間順序附加成獨立區塊，不計入輪數、後面不接 Agent 區塊（R1）。
    事件文字先遮罩再存（G2）。
    """
    _append_turn(state, Turn(kind="event", t_user=ts, user_text=redact_text(text, config)))


def _start_human_turn(state: SessionState, ts: str, raw_text: str, config: Config) -> None:
    """開新的一輪真人輸入（去注入區塊、遮罩後才存，G2）。"""
    state.pending_command_turn = None
    cleaned = redact_text(strip_injected_blocks(raw_text), config)
    _append_turn(state, Turn(kind="turn", t_user=ts, user_text=cleaned))


_COMMAND_NAME_RE = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_COMMAND_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
_LOCAL_COMMAND_STDOUT_RE = re.compile(
    r"<local-command-stdout>(.*?)</local-command-stdout>", re.DOTALL
)


def _first_group(pattern: re.Pattern[str], text: str) -> str:
    """回傳 pattern 在 text 中第一個符合處的第 1 組（去頭尾空白）；沒有符合就回傳空字串。"""
    match = pattern.search(text)
    return match.group(1).strip() if match else ""


def _handle_command_row(content: str, ts: str, state: SessionState, config: Config) -> None:
    """處理 slash 指令回顯行：附加一個獨立的「指令」區塊並記下 pending 指標等待 stdout。

    指令不是一輪（R1）：不計入輪數、後面不接 Agent 區塊，依處理順序插在前後兩輪之間。
    指令參數先遮罩再存（G2）。
    """
    name = _first_group(_COMMAND_NAME_RE, content)
    args = _first_group(_COMMAND_ARGS_RE, content)
    label = redact_text(f"{name} {args}".strip(), config)
    _append_turn(state, Turn(kind="command", t_user=ts, user_text=label))
    state.pending_command_turn = len(state.turns) - 1


def _handle_command_stdout_row(content: str, state: SessionState, config: Config) -> None:
    """把 local-command-stdout 的文字（先遮罩、再截 200 字）附加到剛才那個指令區塊。

    遮罩必須在截斷之前（G2）：先截斷的話，被切開的密鑰可能不再符合樣式而漏遮。
    """
    idx = state.pending_command_turn
    state.pending_command_turn = None
    if idx is None or idx >= len(state.turns):
        return
    stdout = strip_ansi_escapes(_first_group(_LOCAL_COMMAND_STDOUT_RE, content))
    text = redact_text(stdout, config)
    if text:
        state.turns[idx].user_text += f" → {_truncate(text, 200)}"


_BASH_INPUT_RE = re.compile(r"<bash-input>(.*?)</bash-input>", re.DOTALL)
_BASH_STDOUT_RE = re.compile(r"<bash-stdout>(.*?)</bash-stdout>", re.DOTALL)
_BASH_STDERR_RE = re.compile(r"<bash-stderr>(.*?)</bash-stderr>", re.DOTALL)
_BASH_NO_OUTPUT = "(Bash completed with no output)"  # Claude Code 對空輸出的固定佔位字


def _handle_bash_input_row(text: str, ts: str, state: SessionState, config: Config) -> None:
    """B1：``!`` 前綴的終端指令附加成獨立的「終端指令」區塊，並記下 pending 指標等輸出。"""
    command = redact_text(_first_group(_BASH_INPUT_RE, text), config)
    _append_turn(state, Turn(kind="bash", t_user=ts, user_text=f"$ {command}"))
    state.pending_bash_turn = len(state.turns) - 1


def _handle_bash_output_row(text: str, ts: str, state: SessionState, config: Config) -> None:
    """B1：把 bash-stdout 與 bash-stderr 合併成終端指令區塊的第二行。

    先去 ANSI、遮罩，再截 200 字（G2 的順序）；空輸出寫「（無輸出）」。沒有前導
    bash-input 的孤立輸出，記成一個「終端輸出」事件區塊。
    """
    idx = state.pending_bash_turn
    state.pending_bash_turn = None
    stdout = _first_group(_BASH_STDOUT_RE, text)
    stdout = "" if stdout == _BASH_NO_OUTPUT else stdout
    stderr = _first_group(_BASH_STDERR_RE, text)
    merged = redact_text(strip_ansi_escapes("\n".join(p for p in (stdout, stderr) if p)), config)
    output = _truncate(merged, 200) if merged else "（無輸出）"
    if idx is not None and idx < len(state.turns) and state.turns[idx].kind == "bash":
        state.turns[idx].user_text += f"\n→ {output}"
    else:
        _append_event_block(state, ts, f"終端輸出 → {output}", config)


def _append_unique(values: list[str], value: object) -> None:
    """value 是非空字串、而且還不在 values 裡時才附加（保留第一次出現的順序）。"""
    if isinstance(value, str) and value and value not in values:
        values.append(value)


def _capture_common_fields(obj: dict[str, object], state: SessionState) -> None:
    """從任一型別的 transcript 行擷取共同欄位（version/gitBranch/cwd/timestamp/permissionMode）。

    ``cwd`` 額外分兩軌：``state.cwd`` 永遠是最新看到的值（供表頭顯示）；
    ``state.routing_anchor_cwd`` 只在第一次看到 cwd 時設定、之後固定不變，供路由決策
    使用（R6：session 中途 cd 不能讓紀錄跳到別的 repo）。
    """
    for key, attr in (
        ("version", "tool_version"),
        ("gitBranch", "git_branch"),
        ("cwd", "cwd"),
        ("timestamp", "last_seen_at"),
    ):
        value = obj.get(key)
        if isinstance(value, str) and value:
            setattr(state, attr, value)
            if key == "cwd" and not state.routing_anchor_cwd:
                state.routing_anchor_cwd = value
    _append_unique(state.permission_modes, obj.get("permissionMode"))


def _record_tool_use(
    block: dict[str, object], turn: Turn, state: SessionState, config: Config
) -> None:
    """把一個 tool_use 區塊記進本輪的工具清單與 session 的工具統計（摘要與 subagent 類型都先遮罩）。"""
    name = block.get("name", "")
    if not name:
        return
    tool_input = block.get("input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    turn.tools.append(ToolCall(name=name, summary=summarize_tool_use(name, tool_input, config)))
    state.tool_counts[name] = state.tool_counts.get(name, 0) + 1
    if name == "Agent":
        subtype = redact_text(str(tool_input.get("subagent_type") or "unknown"), config)
        state.agent_subagent_counts[subtype] = state.agent_subagent_counts.get(subtype, 0) + 1


def _apply_assistant_line(obj: dict[str, object], state: SessionState, config: Config) -> None:
    """套用一行 ``type=="assistant"``：收模型/effort/entrypoint、回覆文字、工具呼叫。"""
    _capture_common_fields(obj, state)
    message = obj.get("message")
    message = message if isinstance(message, dict) else {}
    model = message.get("model")
    if isinstance(model, str) and not model.startswith("<"):
        _append_unique(state.models, model)
    _append_unique(state.efforts, obj.get("effort"))
    _append_unique(state.entrypoints, obj.get("entrypoint"))

    turn = _current_block(state)
    content = message.get("content")
    text_parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block_type == "text" and block.get("text"):
                text_parts.append(block["text"])
            elif block_type == "tool_use":
                _record_tool_use(block, turn, state, config)
    elif isinstance(content, str) and content:
        text_parts.append(content)
    if text_parts:
        text = redact_text(strip_injected_blocks("".join(text_parts)), config)  # G2：先遮罩再存
        turn.agent_texts.append(AgentText(ts=str(obj.get("timestamp", "")), text=text))
        turn.provisional_text = None


# B2(b)：舊格式（整個 session 還沒出現過 origin）啟發式要排除的系統產生內容開頭。
_NON_HUMAN_PREFIXES = (
    "<bash-input>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<command-name>",
    "<local-command-stdout>",
    "<local-command-caveat>",
    "<task-notification>",
    "<system-reminder>",
    "[Request interrupted by user",
    "Another Claude session sent a message",
)


def _apply_user_line(obj: dict[str, object], state: SessionState, config: Config) -> None:
    """套用一行 ``type=="user"``：判定真人輸入／指令／中斷／peer 回報等並分派。"""
    _capture_common_fields(obj, state)
    message = obj.get("message")
    message = message if isinstance(message, dict) else {}
    content = message.get("content")
    ts = str(obj.get("timestamp", ""))
    if isinstance(obj.get("origin"), dict):
        state.seen_origin = True

    # tool_result 行永遠不當作真人輸入，內容也永不外流。
    if _has_block_of_type(content, "tool_result"):
        return
    text = _extract_text(content)
    stripped = text.lstrip()
    if stripped.startswith("<bash-input>"):
        _handle_bash_input_row(stripped, ts, state, config)
        return
    if stripped.startswith(("<bash-stdout>", "<bash-stderr>")):
        _handle_bash_output_row(stripped, ts, state, config)
        return
    state.pending_bash_turn = None  # 「緊接著」：其他任何 user 行都會打斷終端指令與輸出的配對
    if isinstance(content, str):
        if content.lstrip().startswith("<command-name>"):
            _handle_command_row(content, ts, state, config)
            return
        if "<local-command-stdout>" in content:
            _handle_command_stdout_row(content, state, config)
            return
        if "<local-command-caveat>" in content:
            return

    if text.startswith("[Request interrupted by user"):
        _current_block(state).interrupted = True
        return
    if obj.get("isCompactSummary"):
        _append_event_block(state, ts, "（context 壓縮）", config)
        return

    origin = obj.get("origin")
    if isinstance(origin, dict):
        kind = origin.get("kind")
        if kind == "human" and text:
            _start_human_turn(state, ts, text, config)
        elif kind == "auto-continuation":
            _append_event_block(state, ts, "（自動續行）", config)
        # 其餘 kind（peer、task-notification 或未知）都不是真人，安靜略過。
        return

    # B2(a)：出現過帶 origin 的 user 行之後，沒有 origin 的行都是系統產生的，不是真人。
    if state.seen_origin or obj.get("isMeta"):
        return
    # 沒有 origin 欄位的舊格式：退回啟發式判定；B2(b) 先排除系統產生的內容開頭。
    if stripped.startswith(_NON_HUMAN_PREFIXES):
        return
    if (isinstance(content, str) or _has_block_of_type(content, "text")) and text:
        _start_human_turn(state, ts, text, config)


def _apply_system_line(obj: dict[str, object], state: SessionState, config: Config) -> None:
    """套用一行 ``type=="system"``：依 subtype 分派（api_error/informational/away_summary/...）。"""
    _capture_common_fields(obj, state)
    ts = str(obj.get("timestamp", ""))
    subtype = obj.get("subtype")
    if subtype == "api_error":
        error = obj.get("error")
        error = error if isinstance(error, dict) else {}
        text = error.get("formatted") or error.get("message") or "未知錯誤"
        _append_event_block(state, ts, f"⚠ API 錯誤：{text}", config)
    elif subtype == "informational":
        # 先遮罩再截 120 字（G2）：先截斷的話，被切開的密鑰可能不再符合樣式而漏遮。
        content = redact_text(str(obj.get("content", "")), config)[:120]
        _append_event_block(state, ts, f"ℹ {content}", config)
    elif subtype == "away_summary":
        content = str(obj.get("content", "")).removesuffix(" (disable recaps in /config)")
        state.away_summary = redact_text(content.strip(), config)
    elif subtype == "turn_duration":
        duration = obj.get("durationMs")
        if isinstance(duration, (int, float)):
            state.turn_duration_ms_total += int(duration)
    elif subtype == "local_command":
        content = obj.get("content")
        if isinstance(content, str) and content.lstrip().startswith("<command-name>"):
            _handle_command_row(content, ts, state, config)
    # stop_hook_summary 與其他未知 subtype：與紀錄無關，略過。


def _apply_line(obj: dict[str, object], state: SessionState, config: Config) -> None:
    """單行 transcript 的總分派器。"""
    if obj.get("isSidechain"):
        return
    line_type = obj.get("type")
    if line_type == "assistant":
        _apply_assistant_line(obj, state, config)
    elif line_type == "user":
        _apply_user_line(obj, state, config)
    elif line_type == "system":
        _apply_system_line(obj, state, config)
    elif line_type == "ai-title":
        title = obj.get("aiTitle")
        if isinstance(title, str) and title.strip():
            state.last_ai_title = redact_text(title.strip(), config)
    elif line_type == "permission-mode":
        _append_unique(state.permission_modes, obj.get("permissionMode"))
    # 其餘型別（attachment、mode、last-prompt、queue-operation、file-history-snapshot、
    # file-history-delta、atis-latch、cost-state 等）：與紀錄無關，略過。


def _is_skipped_entrypoint(entrypoint: object, config: Config) -> bool:
    """entrypoint 是否以 ``skip_entrypoint_prefixes`` 任一前綴開頭（headless，整個 session 不記）。"""
    return isinstance(entrypoint, str) and any(
        entrypoint.startswith(prefix) for prefix in config.skip_entrypoint_prefixes
    )


def _looks_headless(objs: list[dict[str, object]], config: Config) -> bool:
    """檢查這批新解析出的 assistant 行是否有 entrypoint 命中 skip_entrypoint_prefixes。"""
    return any(
        obj.get("type") == "assistant" and _is_skipped_entrypoint(obj.get("entrypoint"), config)
        for obj in objs
    )


def _apply_provisional(state: SessionState, last_assistant_message: str, config: Config) -> None:
    """Stop 競態：最後一個區塊還沒有任何 assistant 文字時，先用 stdin 的文字（遮罩後）暫代結論。

    B4：暫代結論跟 assistant 輸出一樣歸到時間軸上最後一個區塊；一個區塊都沒有時不無中生有。
    """
    if state.turns and not state.turns[-1].agent_texts:
        cleaned = strip_injected_blocks(last_assistant_message)
        state.turns[-1].provisional_text = redact_text(cleaned, config)


# ---------------------------------------------------------------------------
# 結論 / 過程軌跡 / 結局
# ---------------------------------------------------------------------------


def _select_conclusion_and_trail(turn: Turn, config: Config) -> tuple[AgentText | None, list[str]]:
    """選出這輪的「結論」（含〔推播〕的最後一則，否則最長一則）與「過程」軌跡。"""
    texts = turn.agent_texts
    if not texts:
        return None, []
    idx = next((i for i in reversed(range(len(texts))) if "〔推播〕" in texts[i].text), None)
    if idx is None:
        idx = max(range(len(texts)), key=lambda i: len(texts[i].text))
    trail: list[str] = []
    for i, agent_text in enumerate(texts):
        if i == idx:
            continue
        if len(trail) >= config.max_trail_items:
            break
        lines = agent_text.text.splitlines()
        first_line = redact_text(lines[0] if lines else "", config)
        trail.append(_truncate(first_line, config.trail_item_max_chars))
    return texts[idx], trail


def _last_turn_conclusion_text(state: SessionState, config: Config) -> str:
    """取得最後一個 Agent 區塊的結論文字（已去注入區塊＋遮罩，供推播標記與 outcome 共用）。

    B4：真人輪一定有 Agent 區塊，獨立區塊只有底下有 assistant 輸出時才有；尾端沒有回覆的
    獨立區塊（例如最後一個 slash 指令）不算，往前找。
    """
    last_turn = next(
        (t for t in reversed(state.turns) if t.kind == "turn" or _has_agent_output(t)), None
    )
    if last_turn is None:
        return ""
    chosen, _ = _select_conclusion_and_trail(last_turn, config)
    raw = chosen.text if chosen is not None else (last_turn.provisional_text or "")
    return redact_text(strip_injected_blocks(raw), config)


_NOTIFY_RE = re.compile(r"〔推播〕\s*([✅❌💬⏳])\s*(.*)")


def _extract_notify_marker(text: str) -> str | None:
    """在文字中找最後一個〔推播〕標記，回傳「符號 概要（≤60字）」；找不到回傳 ``None``。"""
    if not text:
        return None
    last_match = None
    for line in text.splitlines():
        match = _NOTIFY_RE.search(line)
        if match:
            last_match = match
    if last_match is None:
        return None
    symbol, summary = last_match.group(1), last_match.group(2).strip()
    return f"{symbol} {summary[:60]}".strip()


def _is_stale(last_seen_at: str, stale_minutes: float) -> bool:
    """最後活動時間距今是否已超過 stale_minutes 分鐘；時間解析不了一律不算過期。"""
    last_seen = _parse_iso(last_seen_at)
    if last_seen is None:
        return False
    age = datetime.datetime.now(datetime.timezone.utc) - last_seen
    return age.total_seconds() / 60.0 > stale_minutes


def _resolve_outcome(state: SessionState, config: Config, event: str) -> None:
    """依優先序決定 session 的「結局」欄位：推播標記 > 已收尾 > sweep 過期偵測 > 進行中。"""
    marker = _extract_notify_marker(_last_turn_conclusion_text(state, config))
    if marker:
        state.outcome = marker
    elif state.ended:
        # SessionEnd 的 reason（clear、resume、logout、prompt_input_exit、other）原樣放進括號。
        state.outcome = f"結束（{state.end_reason or 'other'}）"
    elif event == "sweep" and _is_stale(state.last_seen_at, config.stale_minutes):
        state.outcome = "⏹ 未收尾"
    else:
        state.outcome = "⏳ 進行中"


def _derive_title(raw: str, config: Config) -> str:
    """把任何來源的原始標題（ai-title 或第一句真人輸入）轉成可用的標題。

    F1（2026-09-26 第 3 輪修正）：一定先 :func:`redact_text` 再 :func:`clean_title`。
    標題同時會進檔名、frontmatter 的 ``title:`` 與 H1，漏遮就是三處外洩；而且遮罩必須在
    截斷之前做，否則被 40 字截斷切開的密鑰可能不再符合遮罩樣式，前半段照樣外洩。
    """
    return clean_title(redact_text(raw, config), config.title_max_chars)


def _resolve_title(state: SessionState, config: Config) -> None:
    """第一次渲染時決定標題：有 ai-title 就用它，否則用第一句真人輸入前 N 字（一律先遮罩）。"""
    if state.title:
        return
    if state.last_ai_title:
        state.title = _derive_title(state.last_ai_title, config)
        state.title_source = "ai-title"
        return
    first_human = next((t.user_text for t in state.turns if t.kind == "turn" and t.user_text), "")
    state.title = _derive_title(first_human, config) if first_human else "session"
    state.title_source = "first-prompt"


def _maybe_rename_title(state: SessionState, config: Config, existing_ids: set[str]) -> None:
    """只在「檔案內只有這個 session」且 ai-title 首次出現時，允許改名一次（新標題同樣先遮罩）。"""
    if (
        state.title_source == "first-prompt"
        and not state.renamed
        and state.last_ai_title
        and existing_ids <= {state.session_id}
    ):
        state.title = _derive_title(state.last_ai_title, config)
        state.title_source = "ai-title"
        state.renamed = True


# ---------------------------------------------------------------------------
# 渲染（表頭、輪次、整份文件）
# ---------------------------------------------------------------------------


def _render_tool_stats(state: SessionState) -> str:
    """渲染表頭的「工具統計」一行；Agent 額外附上 subagent_type 細目。"""
    parts = []
    for name, count in state.tool_counts.items():
        if name == "Agent" and state.agent_subagent_counts:
            detail = "、".join(f"{k}×{v}" for k, v in state.agent_subagent_counts.items())
            parts.append(f"Agent×{count}（{detail}）")
        else:
            parts.append(f"{name}×{count}")
    return "、".join(parts)


def _render_branch(state: SessionState) -> str:
    """依 R4（2026-09-26 送驗前規格修正）決定 branch 顯示文字。

    路由結果不是 repo 時一律「無」（非 git 目錄的 gitBranch 常被 Claude Code 寫成
    "HEAD"，不能照字面顯示）；是 repo 且值為 ``HEAD`` 時顯示「HEAD（detached）」；
    其他情況照原始欄位值顯示。
    """
    if not state.is_repo:
        return "無"
    if state.git_branch == "HEAD":
        return "HEAD（detached）"
    return state.git_branch or "無"


def _join_or_unknown(values: list[str]) -> str:
    """以「, 」串接清單；清單為空時回傳「未知」。"""
    return ", ".join(values) if values else "未知"


def _render_header(state: SessionState, config: Config, ordinal: int) -> str:
    """渲染單一 session 的表頭區塊。"""
    short_id = state.session_id[:8]
    start_hhmm = _format_hhmm(state.started_at, config.utc_offset_hours)
    end_hhmm = _format_hhmm(state.last_seen_at, config.utc_offset_hours)
    turn_count = sum(1 for t in state.turns if t.kind == "turn")  # R3：輪數只算真人輸入的輪
    lines = [
        f"## Session {ordinal} · {state.tool} {state.tool_version or '未知版本'} · {short_id}",
        f"- 模型：{_join_or_unknown(state.models)}",
        f"- effort：{_join_or_unknown(state.efforts)}",
        f"- 介面：{_join_or_unknown(state.entrypoints)}",
        f"- 權限模式：{_join_or_unknown(state.permission_modes)}",
        (
            f"- 時段：{start_hhmm} – {end_hhmm}（UTC+{config.utc_offset_hours}）"
            f"· 輪數：{turn_count} · 結局：{state.outcome}"
        ),
        f"- cwd：{state.cwd or '未知'} · branch：{_render_branch(state)}",
    ]
    if state.primary_skip_reason:
        # 只有正本被公開 repo 防護略過時才多這一行，正本有寫的文件格式完全不變。
        lines.append(f"- 正本：略過（{_primary_skip_label(state.primary_skip_reason)}）")
    lines.append(f"- 工具統計：{_render_tool_stats(state) or '無'}")
    if state.away_summary:
        # 自動回顧是 Claude Code 依對話內容產生的自由文字：一樣要遮罩；它渲染在 begin/end
        # 標記之間，也要中和 HTML 註解標記。
        away_summary = neutralize_comment_markers(redact_text(state.away_summary, config))
        lines.append(f"- 自動回顧（Claude Code 產生）：{away_summary}")
    if state.turn_duration_ms_total:
        lines.append(f"- 工作時間：{_format_duration(state.turn_duration_ms_total)}")
    return "\n".join(lines)


def _render_agent_lines(turn: Turn, user_hhmm: str, config: Config) -> list[str]:
    """渲染一個區塊的「Agent」區塊：結論（或 Stop 競態的暫代結論）、過程、工具與中斷標記。"""
    chosen, trail = _select_conclusion_and_trail(turn, config)
    if chosen is not None:
        conclusion: str | None = chosen.text
        agent_ts = chosen.ts
    else:
        # R2：真人輸入之後到下一則真人輸入之間完全沒有 assistant 文字（不論有無工具呼叫）、
        # 也沒有暫代結論時，一律顯示「（無回應）」，不要顯示「（空白）」。
        conclusion = turn.provisional_text or None
        agent_ts = turn.t_user
    agent_hhmm = _format_hhmm(agent_ts, config.utc_offset_hours) if agent_ts else user_hhmm
    lines = ["", f"#### {agent_hhmm} Agent"]
    if conclusion is None:
        lines.append("> （無回應）")
    else:
        lines.append(render_quoted_block(conclusion, config, max_chars=config.assistant_max_chars))
    lines.extend(f"- 過程：{neutralize_comment_markers(item)}" for item in trail)
    lines.extend(render_tools_lines(turn.tools, config))
    if turn.interrupted:
        lines.append("- ⏹ 使用者中斷")
    return lines


_INDEPENDENT_BLOCK_HEADINGS = {"command": "指令", "event": "事件", "bash": "終端指令"}


def render_session_block(state: SessionState, config: Config, ordinal: int) -> str:
    """渲染單一 session 的完整段落（含 begin/end 標記，供整份文件合併／替換用）。

    Args:
        state: 該 session 的完整狀態。
        config: 執行期設定。
        ordinal: 這個 session 在所屬文件中的序號（``## Session N``）。

    Returns:
        以 ``<!-- agentlog:begin <id> -->`` 開頭、``<!-- agentlog:end <id> -->`` 結尾的區塊文字。
    """
    header = _render_header(state, config, ordinal)
    body_lines: list[str] = ["", "### [決策紀錄]"]
    for turn in state.turns:
        hhmm = _format_hhmm(turn.t_user, config.utc_offset_hours)
        quoted_user_text = render_quoted_block(turn.user_text, config)
        heading = _INDEPENDENT_BLOCK_HEADINGS.get(turn.kind)
        if heading is not None:
            # R1／B1：指令、終端指令與其他不屬於任何真人輸入的獨立事件，各自是獨立區塊，
            # 依處理順序插在前後兩輪之間，不計入輪數；B4：底下有 assistant 輸出才接 Agent 區塊。
            body_lines += ["", f"#### {hhmm} {heading}", quoted_user_text]
            if _has_agent_output(turn):
                body_lines += _render_agent_lines(turn, hhmm, config)
            continue
        body_lines += ["", f"#### {hhmm} 使用者", quoted_user_text]
        body_lines += _render_agent_lines(turn, hhmm, config)
    block_body = "\n".join(body_lines)
    sid = state.session_id
    return f"<!-- agentlog:begin {sid} -->\n{header}\n{block_body}\n<!-- agentlog:end {sid} -->"


_SESSION_ID_RE = re.compile(r"<!-- agentlog:begin (\S+?) -->")


def _list_session_ids(text: str | None) -> list[str]:
    """依出現順序列出文件中所有 session 區塊的 id。"""
    if not text:
        return []
    return _SESSION_ID_RE.findall(text)


def _body_only(text: str) -> str:
    """去掉 frontmatter 與 H1 標題，只留下 session 區塊本體。"""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            text = text[end + 5 :]
    text = text.lstrip("\n")
    first_line, _, rest = text.partition("\n")
    if first_line.startswith("# "):
        text = rest
    return text.lstrip("\n")


def _session_date(state: SessionState, config: Config) -> str:
    """session 的日期 ``YYYY-MM-DD``（依 ``started_at``；還沒有 started_at 就用現在時間）。"""
    return _format_date(state.started_at or _now_iso(), config.utc_offset_hours)


def _render_frontmatter(
    state: SessionState, config: Config, date_str: str, all_ids: list[str]
) -> str:
    """渲染整份文件的 YAML frontmatter。"""
    lines = [
        "---",
        "type: agent-log",
        f"author: {config.author}",
        f"date: {date_str}",
        f"title: {state.title}",
        f"project: {state.project}",
        f"repo_root: {state.repo_root or 'none'}",
        f"remote: {state.remote or 'none'}",
        "tool: claude-code",
        f"tool_version: {state.tool_version or 'unknown'}",
        f"sessions: [{', '.join(all_ids)}]",
        "index: false",
        "tags: [agent-log]",
        "---",
    ]
    return "\n".join(lines)


def _build_full_document(existing_text: str | None, state: SessionState, config: Config) -> str:
    """把（可能已存在的）文件與這個 session 的最新內容合併，回傳完整新文件文字。

    其他 session 的區塊原樣保留；本 session 的區塊整段重渲染後替換（或在檔案不存在/
    尚未含本 session 時附加到最後）。

    Args:
        existing_text: 目標檔案目前的完整內容；``None`` 代表檔案還不存在。
        state: 目前這個 session 的狀態。
        config: 執行期設定。

    Returns:
        完整的新文件文字（含 frontmatter、H1 標題、所有 session 區塊）。
    """
    all_ids = _list_session_ids(existing_text)
    if state.session_id not in all_ids:
        all_ids.append(state.session_id)
    new_block = render_session_block(state, config, all_ids.index(state.session_id) + 1)

    if existing_text:
        existing_body = _body_only(existing_text)
        own_block_re = re.compile(
            re.escape(f"<!-- agentlog:begin {state.session_id} -->")
            + r".*?"
            + re.escape(f"<!-- agentlog:end {state.session_id} -->"),
            re.DOTALL,
        )
        new_body, replaced = own_block_re.subn(lambda _m: new_block, existing_body, count=1)
        if not replaced:
            new_body = existing_body.rstrip("\n") + "\n\n" + new_block + "\n"
    else:
        new_body = new_block + "\n"

    date_str = _session_date(state, config)
    frontmatter = _render_frontmatter(state, config, date_str, all_ids)
    return f"{frontmatter}\n# {date_str} {state.title}\n\n{new_body}"


# ---------------------------------------------------------------------------
# 路由（repo / vault / 排除）
# ---------------------------------------------------------------------------


def _path_or_none(value: str | None) -> Path | None:
    """把可能為空的路徑字串轉成 :class:`Path`；空字串或 ``None`` 一律回傳 ``None``。

    R9（2026-09-26 第 2 次隔離修正）：沒有 cwd 就是沒有。空字串絕不能變成 ``Path("")``
    （等於 ``Path(".")``），否則會被路由或寫檔解析成行程目前工作目錄——那正是隔離事故的根因。
    """
    return Path(value) if value else None


def _resolve_or_self(path: Path) -> Path:
    """回傳 ``path.resolve()``；解析失敗（OSError）時原樣回傳 path。"""
    try:
        return path.resolve()
    except OSError:
        return path


def _is_valid_git_marker(git_marker: Path) -> bool:
    """R7（2026-09-26 第 2 次隔離修正）：``.git`` 存在不代表它是「有效」的 repo 標記。

    ``.git`` 是資料夾時必須含 ``HEAD`` 檔才算數；``.git`` 是檔案時內容必須以
    ``gitdir:`` 開頭（worktree 轉址）才算數。實測 ``D:\\sample-app\\.git`` 只有一個
    空的 ``info`` 子資料夾、沒有 ``HEAD``，git 本身也不認得它是 repo，這種半殘的
    ``.git`` 不該被判成 repo。

    Args:
        git_marker: 候選目錄底下的 ``.git`` 路徑（呼叫端保證它 ``.exists()``）。

    Returns:
        是否為有效的 git 標記。
    """
    if git_marker.is_dir():
        return (git_marker / "HEAD").is_file()
    if git_marker.is_file():
        try:
            with git_marker.open("r", encoding="utf-8", errors="replace") as f:
                head = f.read(64)
        except OSError:
            return False
        return head.lstrip().startswith("gitdir:")
    return False


def find_git_root(cwd: Path) -> Path | None:
    """從 cwd 往上找含「有效」``.git`` 標記（見 :func:`_is_valid_git_marker`）的目錄。

    R9（2026-09-26 第 2 次隔離修正）：只接受絕對路徑；``cwd`` 是相對路徑（包括
    ``Path("")``、``Path(".")`` 這類會被 ``.resolve()`` 悄悄接到「行程目前工作目錄」
    的輸入）一律直接回傳 ``None``，絕不能讓路由跳去呼叫端當下的工作目錄找 ``.git``。
    """
    if not cwd.is_absolute():
        return None
    current = _resolve_or_self(cwd)
    seen: set[Path] = set()
    while current not in seen:
        seen.add(current)
        git_marker = current / ".git"
        if git_marker.exists() and _is_valid_git_marker(git_marker):
            return current
        if current.parent == current:
            return None
        current = current.parent
    return None


@dataclass
class Routing:
    """一次事件的檔案路由決策。

    ``excluded`` 只在錨點命中 ``exclude_cwd_prefixes`` 時為真，讓乾跑預覽說得清楚「為什麼
    不會產生任何檔案」（另一種情況是 ``vault_copy_dir`` 為空、錨點又不在 git repo 內）。
    """

    write_primary: bool
    write_copy: bool
    project: str
    repo_root: str
    excluded: bool = False


def _is_home_or_drive_root(path: Path) -> bool:
    """判斷 path 是不是使用者家目錄或磁碟根目錄（R5 的 ``_no-repo`` 判定用）。"""
    resolved = _resolve_or_self(path)
    if resolved.parent == resolved:  # 磁碟根目錄的 parent 等於自己
        return True
    home = _resolve_or_self(Path.home())
    return os.path.normcase(str(resolved)) == os.path.normcase(str(home))


def _is_same_or_under(path: str, base: str) -> bool:
    """path 是否等於 base 或位在 base 底下（只比對正規化後的字串，不碰磁碟、不 resolve）。"""
    norm_path = os.path.normcase(os.path.normpath(path))
    norm_base = os.path.normcase(os.path.normpath(base))
    return norm_path == norm_base or norm_path.startswith(norm_base + os.sep)


def resolve_routing(cwd: Path | None, config: Config) -> Routing:
    """依路由錨點（R6：呼叫端已固定成 session 第一筆帶 cwd 的值）決定要不要寫
    正本／副本，以及 project 名稱。

    R5（2026-09-26 送驗前規格修正）：cwd 不在任何 git repo 時，project 改用錨點的
    最末層資料夾名（例如 ``D:\\sample-app`` 得到 ``sample-app``）；只有錨點等於
    使用者家目錄或磁碟根目錄時才回退成 ``_no-repo``。這兩種情況都只寫副本、不建
    正本，``repo_root`` 一律是空字串（frontmatter 顯示 ``none``）。

    R9（2026-09-26 第 2 次隔離修正）：``cwd`` 為 ``None``（錨點與 stdin 都沒有任何
    cwd 資訊）或不是絕對路徑時，一律視同「沒有 cwd」：不寫正本、只寫副本、
    project 固定 ``_no-repo``。這裡絕對不會去呼叫 ``.resolve()`` 把它接到行程目前
    工作目錄——那正是 2026-09-26 第 2 次隔離事故的根因。

    F3（2026-09-26 第 3 輪修正）：``vault_copy_dir`` 為空字串代表關閉副本，任何情境的
    ``write_copy`` 都是 ``False``。

    Args:
        cwd: 路由錨點；``None`` 代表整個 session 都沒有任何已知的 cwd。
        config: 執行期設定。

    Returns:
        路由決策。
    """
    copy_enabled = bool(config.vault_copy_dir)
    if cwd is None or not cwd.is_absolute():
        return Routing(
            write_primary=False, write_copy=copy_enabled, project="_no-repo", repo_root=""
        )

    if any(_is_same_or_under(str(cwd), prefix) for prefix in config.exclude_cwd_prefixes):
        return Routing(
            write_primary=False, write_copy=False, project="", repo_root="", excluded=True
        )

    if _is_same_or_under(str(cwd), str(Path(config.vault_root))):
        return Routing(
            write_primary=False, write_copy=copy_enabled, project="onedream-vault", repo_root=""
        )

    git_root = find_git_root(cwd)
    if git_root is not None:
        return Routing(
            write_primary=True,
            write_copy=copy_enabled,
            project=git_root.name,
            repo_root=str(git_root),
        )

    if _is_home_or_drive_root(cwd):
        project = "_no-repo"
    else:
        project = _resolve_or_self(cwd).name or "_no-repo"
    return Routing(write_primary=False, write_copy=copy_enabled, project=project, repo_root="")


def build_primary_path(routing: Routing, filename: str, config: Config) -> Path:
    """組出正本路徑：``<repo_root>\\agent-logs\\<author>\\<filename>``。"""
    return Path(routing.repo_root) / "agent-logs" / config.author / filename


def build_copy_path(routing: Routing, filename: str, config: Config) -> Path | None:
    """組出副本路徑：``<vault_copy_dir>\\<project>\\<filename>``。

    ``vault_copy_dir`` 為空字串（關閉副本）時回傳 ``None``，絕不組出 ``<project>\\<filename>``
    這種相對路徑——它會被寫到行程目前工作目錄（2026-09-26 驗收 #18 實測）。
    """
    if not config.vault_copy_dir:
        return None
    return Path(config.vault_copy_dir) / routing.project / filename


def _read_git_remote(repo_root: str) -> str:
    """盡力從 ``.git/config``（含 worktree 的 gitdir 轉址）讀出 origin remote，讀不到回傳空字串。"""
    if not repo_root:
        return ""
    git_marker = Path(repo_root) / ".git"
    config_path = git_marker / "config"
    if git_marker.is_file():
        try:
            content = git_marker.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        match = re.search(r"gitdir:\s*(.+)", content)
        if not match:
            return ""
        gitdir = Path(match.group(1).strip())
        candidate = gitdir / "config"
        config_path = candidate if candidate.is_file() else gitdir.parent.parent / "config"
    if not config_path.is_file():
        return ""
    try:
        text = config_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = re.search(r'\[remote "origin"\][^\[]*?url\s*=\s*(\S+)', text, re.DOTALL)
    if not match:
        return ""
    url = match.group(1).strip()
    # 不論哪種 scheme（https、http、ssh…）都拿掉 URL 裡的帳密（例如 https://<token>@host/）。
    url = re.sub(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^@/]+@", r"\1", url)
    url = re.sub(r"^git@([^:]+):", r"\1/", url)
    url = re.sub(r"^https?://", "", url)
    return url.removesuffix(".git")


# ---------------------------------------------------------------------------
# 公開 repo 防護（正本只在確認 origin 是私有 repo 時才寫）
# ---------------------------------------------------------------------------

VISIBILITY_PRIVATE = "private"
VISIBILITY_PUBLIC = "public"
VISIBILITY_UNKNOWN = "unknown"

_REASON_GUARD_OFF = "guard-off"
_REASON_NO_REMOTE = "no-remote"
_REASON_ALLOWLIST = "allowlist"
_REASON_UNSUPPORTED_HOST = "unsupported-host"
_REASON_LOOKUP_FAILED = "lookup-failed"
_REASON_API_PUBLIC = "api-public"
_REASON_API_PRIVATE = "api-private"

# 表頭「正本：略過（…）」用的中文原因，鍵是 SessionState.primary_skip_reason。
_SKIP_CODE_PUBLIC = "public"
_PRIMARY_SKIP_LABELS: dict[str, str] = {
    _SKIP_CODE_PUBLIC: "公開 repo",
    _REASON_NO_REMOTE: "沒有 remote",
    _REASON_UNSUPPORTED_HOST: "不支援的主機",
    _REASON_LOOKUP_FAILED: "查詢失敗",
}

_NO_NETWORK_ENV = "AGENTLOG_NO_NETWORK"
_VISIBILITY_CACHE_NAME = "visibility_cache.json"
_HTTP_OK = 200
_HTTP_NOT_FOUND = 404
_SECONDS_PER_HOUR = 3600
_URL_SEGMENT_RE = re.compile(r"[A-Za-z0-9._-]+")
_GITHUB_HOST = "github.com"
_GITLAB_HOST = "gitlab.com"


def _primary_skip_label(reason: str) -> str:
    """正本略過原因代碼的中文說明；沒有對應說明時原樣回傳代碼。"""
    return _PRIMARY_SKIP_LABELS.get(reason, reason)


def _http_status(url: str, timeout: float) -> int | None:
    """對 url 發一個未登入的 GET，回傳 HTTP 狀態碼；拿不到回應回傳 ``None``。

    網路呼叫集中在這個小函式，測試可以直接 patch。環境變數 ``AGENTLOG_NO_NETWORK`` 有值時
    絕不建立任何連線（測試用），直接當成沒有回應。404 這類 HTTP 錯誤碼會被 urllib 包成
    ``HTTPError``，這裡把它的狀態碼當成正常結果回傳；逾時與連線失敗則回傳 ``None``。
    """
    if os.environ.get(_NO_NETWORK_ENV):
        return None
    request = urllib.request.Request(url, headers={"User-Agent": "agentlog"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310（固定 https）
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _visibility_api_url(remote: str) -> str | None:
    """把正規化後的 remote（``host/owner/repo``）換成該主機的未登入 repo 查詢網址。

    只支援 github.com（固定兩層）與 gitlab.com（兩層以上，完整路徑 URL 編碼）；其他主機、
    或路徑片段含有奇怪字元時回傳 ``None``，讓呼叫端判成「判定不了」，不去組怪網址。
    """
    host, _, path = remote.partition("/")
    segments = path.removesuffix("/").removesuffix(".git").split("/")
    if not all(_URL_SEGMENT_RE.fullmatch(seg) for seg in segments):
        return None
    host = host.lower()
    if host == _GITHUB_HOST and len(segments) == 2:
        return f"https://api.github.com/repos/{segments[0]}/{segments[1]}"
    if host == _GITLAB_HOST and len(segments) >= 2:
        return (
            "https://gitlab.com/api/v4/projects/"
            f"{urllib.parse.quote('/'.join(segments), safe='')}"
        )
    return None


def _visibility_cache_path(config: Config) -> Path:
    """可見度快取檔路徑 ``<state_dir>\\visibility_cache.json``。"""
    return Path(config.state_dir) / _VISIBILITY_CACHE_NAME


def _load_visibility_cache(config: Config) -> dict[str, dict[str, object]]:
    """讀快取檔；不存在、損毀或結構不對一律當成沒有快取（回傳空 dict）。"""
    try:
        data = json.loads(_visibility_cache_path(config).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)}


def _cache_entry_verdict(entry: dict[str, object], config: Config, now: float) -> str | None:
    """快取條目仍在有效期內且內容合法時回傳判定，否則回傳 ``None``。"""
    verdict = entry.get("verdict")
    checked_at = entry.get("checked_at")
    if verdict not in (VISIBILITY_PUBLIC, VISIBILITY_PRIVATE) or not _is_number(checked_at):
        return None
    age = now - float(checked_at)  # type: ignore[arg-type]
    if age < 0 or age >= config.visibility_cache_hours * _SECONDS_PER_HOUR:
        return None
    return str(verdict)


def _store_visibility_cache(config: Config, key: str, verdict: str, now: float) -> None:
    """把 API 明確回答的結果原子性寫進快取檔（順便清掉過期條目）；失敗只記警告。"""
    path = _visibility_cache_path(config)
    if not guard_write_path(path):
        return
    cache = {
        k: v for k, v in _load_visibility_cache(config).items()
        if _cache_entry_verdict(v, config, now) is not None
    }
    cache[key] = {"verdict": verdict, "checked_at": now}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_then_replace(path, json.dumps(cache, ensure_ascii=False, indent=2))
    except OSError as exc:
        _LOGGER.warning("可見度快取寫入失敗（不影響主流程）：%s（%s）", path, type(exc).__name__)


def judge_repo_visibility(remote: str, config: Config, *, write_cache: bool) -> tuple[str, str]:
    """判定 origin 是不是「確認為私有」；只有私有才允許寫正本。

    順序：防護關閉 → 沒有 remote → allowlist → 不支援的主機 → 快取 → 未登入 API。
    只有 API 明確回 200（公開）或 404（私有）才算有答案、才會進快取；403 限流、5xx、逾時、
    任何例外都是「判定不了」，不快取。

    Args:
        remote: :func:`_read_git_remote` 正規化後的 ``host/owner/repo``，沒有 remote 為空字串。
        config: 提供防護開關、allowlist、快取時效與逾時。
        write_cache: 是否允許寫快取檔（``--dry-run`` 傳 ``False``，只讀不寫）。

    Returns:
        ``(判定, 原因)``；判定是 ``private``、``public``、``unknown`` 其中之一。
    """
    if not config.public_repo_guard:
        return VISIBILITY_PRIVATE, _REASON_GUARD_OFF
    if not remote:
        return VISIBILITY_UNKNOWN, _REASON_NO_REMOTE
    lowered = remote.lower()
    if any(p and lowered.startswith(p.lower()) for p in config.private_remote_allowlist):
        return VISIBILITY_PRIVATE, _REASON_ALLOWLIST
    url = _visibility_api_url(remote)
    if url is None:
        return VISIBILITY_UNKNOWN, _REASON_UNSUPPORTED_HOST

    now = time.time()
    entry = _load_visibility_cache(config).get(lowered)
    cached = _cache_entry_verdict(entry, config, now) if entry is not None else None
    if cached == VISIBILITY_PUBLIC:
        return VISIBILITY_PUBLIC, _REASON_API_PUBLIC
    if cached == VISIBILITY_PRIVATE:
        return VISIBILITY_PRIVATE, _REASON_API_PRIVATE

    try:
        status = _http_status(url, config.visibility_timeout_seconds)
    except Exception as exc:  # noqa: BLE001（網路層任何例外都只能是「判定不了」，不可影響主流程）
        _LOGGER.warning("repo 可見度查詢發生例外，視為判定不了（%s）", type(exc).__name__)
        return VISIBILITY_UNKNOWN, _REASON_LOOKUP_FAILED
    if status == _HTTP_OK:
        verdict, reason = VISIBILITY_PUBLIC, _REASON_API_PUBLIC
    elif status == _HTTP_NOT_FOUND:
        verdict, reason = VISIBILITY_PRIVATE, _REASON_API_PRIVATE
    else:
        return VISIBILITY_UNKNOWN, _REASON_LOOKUP_FAILED
    if write_cache:
        _store_visibility_cache(config, lowered, verdict, now)
    return verdict, reason


def _git_add_best_effort(repo_root: str, file_path: Path) -> None:
    """``git_stage`` 開啟時，盡力 ``git add`` 剛寫入的正本檔（失敗只記警告，不影響主流程）。"""
    if not repo_root:
        return
    try:
        subprocess.run(
            ["git", "-C", repo_root, "add", "--", str(file_path)],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        _LOGGER.warning("git add 失敗（不影響主流程）：%s（%s）", file_path, type(exc).__name__)


# ---------------------------------------------------------------------------
# 寫入層沙箱（R8，2026-09-26 第 2 次隔離修正）
# ---------------------------------------------------------------------------


def _sandbox_root() -> Path | None:
    """回傳 ``AGENTLOG_SANDBOX`` 環境變數指定的沙盒根目錄（已 resolve）；未設定回傳 ``None``。

    這是測試專用的寫入層安全網：一旦設定了這個環境變數，任何寫檔/建目錄/改名/刪除
    只要目標路徑算出來不在這個目錄之內，一律拒絕（見 :func:`guard_write_path`），
    不管上層的路由邏輯是不是算錯了 cwd。正式環境（真正的 hook 呼叫）不會設定這個
    環境變數，所以這一層在生產環境永遠是 no-op。
    """
    value = os.environ.get("AGENTLOG_SANDBOX")
    if not value:
        return None
    try:
        return Path(value).resolve()
    except OSError:
        return None


def guard_write_path(path: Path) -> bool:
    """寫入層最後一道防線：相對路徑一律拒絕；``AGENTLOG_SANDBOX`` 存在時（R8）再確認
    ``path`` 落在沙盒之內才放行。

    相對路徑檢查（F3，2026-09-26 第 3 輪修正）在正式環境同樣生效：相對路徑一定會被
    解析到行程目前工作目錄，而那個目錄可能是任何真實 repo（例如在 ``.claude`` 底下啟動）。

    Args:
        path: 即將寫入/建立/改名/刪除的目標路徑（呼叫端保證是要「動」的那個路徑）。

    Returns:
        ``True`` 表示可以放行；``False`` 表示應該拒絕這次操作（這裡已記 ERROR，呼叫端
        不執行、照樣讓整體流程 exit 0）。
    """
    if not path.is_absolute():
        _LOGGER.error("寫入層拒絕相對路徑：%r（相對路徑會被解析到行程目前工作目錄）", str(path))
        return False
    sandbox = _sandbox_root()
    if sandbox is None:
        return True
    resolved = _resolve_or_self(path)
    if resolved.is_relative_to(sandbox):  # 等同 resolved == sandbox 或 sandbox 是它的上層
        return True
    _LOGGER.error("R8 寫入層沙箱阻擋：%s 不在 AGENTLOG_SANDBOX=%s 之內，拒絕這次寫入", resolved, sandbox)
    return False


# ---------------------------------------------------------------------------
# 鎖
# ---------------------------------------------------------------------------


def acquire_lock(lock_path: Path, timeout_seconds: float, stale_seconds: float) -> bool:
    """用 ``O_CREAT|O_EXCL`` 取得全域鎖；超過 stale 秒數的舊鎖視為殘留並清除。

    Args:
        lock_path: 鎖檔路徑。
        timeout_seconds: 最多重試等待的秒數。
        stale_seconds: 超過幾秒視為殘留鎖。

    Returns:
        是否成功取得鎖。
    """
    if not guard_write_path(lock_path):
        return False
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode("utf-8"))
            finally:
                os.close(fd)
            return True
        except (FileExistsError, PermissionError):
            # Windows 上別的行程正在刪除鎖檔的瞬間，這裡拿到的是 PermissionError，不是
            # FileExistsError；兩者都代表「鎖還在別人手上」，照樣等待。查不到鎖檔時間時
            # 也只等待、不刪除：那通常是鎖剛被釋放，這時去刪會刪到下一個行程剛建立的鎖。
            with contextlib.suppress(OSError):
                if time.time() - lock_path.stat().st_mtime > stale_seconds:
                    lock_path.unlink()
                    continue
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)


def release_lock(lock_path: Path) -> None:
    """釋放全域鎖（找不到也視為成功）。"""
    if not guard_write_path(lock_path):
        return
    with contextlib.suppress(OSError):
        _retry_when_busy(lock_path.unlink)


# ---------------------------------------------------------------------------
# 安裝標記
# ---------------------------------------------------------------------------


def _ensure_installed_marker(state_dir: str) -> None:
    """第一次真正執行事件時，在 state_dir 寫入 ``.installed``（已存在就不動）。"""
    state_path = Path(state_dir)
    marker = state_path / ".installed"
    if not guard_write_path(marker):
        return
    state_path.mkdir(parents=True, exist_ok=True)
    if not marker.exists():
        _write_then_replace(marker, _now_iso())


def _read_installed_marker(state_dir: str) -> datetime.datetime | None:
    """讀取 ``.installed`` 標記的時間；不存在或損毀回傳 ``None``。"""
    marker = Path(state_dir) / ".installed"
    if not marker.exists():
        return None
    try:
        text = marker.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return _parse_iso(text)


# ---------------------------------------------------------------------------
# 寫檔
# ---------------------------------------------------------------------------


# 檔案被占用時每次重試前等待的秒數（總長 0.75 秒）。
_BUSY_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4)


def _retry_when_busy(action: Callable[[], _T]) -> _T:
    """執行 action；檔案被別的程式短暫占用（``PermissionError``）時稍等再試。

    Obsidian、搜尋索引、防毒軟體讀檔的瞬間，Windows 會拒絕取代或刪除那個檔。等待總長不到
    一秒，因為呼叫端多半握著全域鎖；最後一次仍失敗就把例外交給呼叫端。
    """
    for delay in _BUSY_RETRY_DELAYS:
        try:
            return action()
        except PermissionError:
            time.sleep(delay)
    return action()


def _write_then_replace(path: Path, text: str) -> None:
    """先寫同目錄的暫存檔（``<檔名>.tmp<pid>``）再 ``os.replace``，UTF-8 無 BOM、``\\n`` 換行。

    讀者永遠看不到寫到一半的檔案；寫不進去時不留下暫存檔。這裡不檢查路徑：呼叫端必須先過
    :func:`guard_write_path`。
    """
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        _retry_when_busy(functools.partial(os.replace, tmp, path))
    finally:
        with contextlib.suppress(OSError):  # 成功時暫存檔已改名，這裡找不到檔是正常的
            _retry_when_busy(tmp.unlink)


def _atomic_write(path: Path, text: str) -> None:
    """把文字原子性地寫入檔案（缺的上層目錄會先建立）。

    R8：寫之前先過 :func:`guard_write_path`；沙箱阻擋時安靜放棄（guard 已經記過 ERROR）。
    """
    if not guard_write_path(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_then_replace(path, text)


def _cleanup_old_path(old_path: Path | None, new_path: Path) -> None:
    """改名後，把舊路徑的檔案刪掉（新舊相同就不動）。"""
    if old_path is None or old_path == new_path or not old_path.exists():
        return
    if not guard_write_path(old_path):
        return
    try:
        _retry_when_busy(old_path.unlink)
    except OSError:
        _LOGGER.warning("清理舊檔失敗：%s", old_path)


def _read_first_existing(candidates: list[Path | None]) -> str | None:
    """依序看候選路徑，回傳第一個存在的檔案內容；都不存在回傳 ``None``。

    Raises:
        OSError: 檔案存在但讀不到。不可以當成「不存在」，也不可以改用下一個候選：副本可能
            比正本舊，呼叫端拿它重寫正本，會把正本裡其他 session 的紀錄蓋掉。
    """
    for p in candidates:
        if p is None or not p.exists():
            continue
        try:
            return _retry_when_busy(
                functools.partial(p.read_text, encoding="utf-8", errors="replace")
            )
        except FileNotFoundError:
            continue
    return None


def _apply_routing(state: SessionState, config: Config, *, dry_run: bool = False) -> Routing:
    """算出這個 session 的路由，並把 project、repo_root、is_repo、remote 寫回 state。

    R6：路由一律用固定下來的錨點 ``routing_anchor_cwd``（session 第一筆帶 cwd 的值），不用這次
    事件當下最新的 cwd；錨點與 stdin 都沒有 cwd 時傳 ``None``（R9，見 :func:`_path_or_none`）。

    公開 repo 防護：錨點在 git repo 內（原本會寫正本）時，用 :func:`judge_repo_visibility`
    判定 origin；不是「確認私有」就把這次的 ``write_primary`` 改成 ``False``，並把原因代碼記進
    ``state.primary_skip_reason``。判定每個 session 只做一次，結果存在 state，之後的事件直接沿用
    （升級前建立、state 裡沒有判定的 session 在下一個事件補算）。

    Args:
        state: 這個 session 的狀態，會被就地更新。
        config: 執行期設定。
        dry_run: 為 ``True`` 時可以讀快取、查網路，但絕不寫快取檔。
    """
    routing = resolve_routing(_path_or_none(state.routing_anchor_cwd or state.cwd), config)
    state.project = routing.project
    state.repo_root = routing.repo_root
    state.is_repo = routing.write_primary  # R4：必須代表「錨點在 git repo 內」，不受防護影響
    state.remote = _read_git_remote(routing.repo_root)
    state.primary_skip_reason = ""
    if not routing.write_primary:
        return routing
    if not state.visibility_verdict:
        state.visibility_verdict, state.visibility_reason = judge_repo_visibility(
            state.remote, config, write_cache=not dry_run
        )
        _LOGGER.info(
            "repo 可見度判定（session=%s）：%s（%s）",
            state.session_id, state.visibility_verdict, state.visibility_reason,
        )
    if state.visibility_verdict != VISIBILITY_PRIVATE:
        state.primary_skip_reason = (
            _SKIP_CODE_PUBLIC
            if state.visibility_verdict == VISIBILITY_PUBLIC
            else state.visibility_reason
        )
        routing = dataclasses.replace(routing, write_primary=False)
    return routing


def _write_outputs(state: SessionState, config: Config) -> None:
    """依路由規則把正本／副本寫到磁碟；處理標題改名與同日同題合併。"""
    routing = _apply_routing(state, config)
    if state.primary_skip_reason and state.log_path:
        # 防護只管「之後不再寫」，不刪除檔案：升級前（或判定改變前）已經寫過的正本留給使用者處理。
        _LOGGER.warning(
            "正本被公開 repo 防護略過（原因 %s），先前已寫的正本不會刪除：%s（session=%s）",
            state.primary_skip_reason, state.log_path, state.session_id,
        )
    if not routing.write_primary and not routing.write_copy:
        state.log_path = ""
        state.copy_path = ""
        return

    _resolve_title(state, config)
    old_primary = _path_or_none(state.log_path)
    old_copy = _path_or_none(state.copy_path)
    probe_existing = _read_first_existing([old_primary, old_copy])
    _maybe_rename_title(state, config, set(_list_session_ids(probe_existing)))

    filename = build_filename(_session_date(state, config), state.title)
    primary_path = build_primary_path(routing, filename, config) if routing.write_primary else None
    copy_path = build_copy_path(routing, filename, config) if routing.write_copy else None

    current_existing = _read_first_existing([primary_path, copy_path])
    if current_existing is None:
        current_existing = probe_existing
    new_text = _build_full_document(current_existing, state, config)

    if primary_path is not None:
        _atomic_write(primary_path, new_text)
        _cleanup_old_path(old_primary, primary_path)
        state.log_path = str(primary_path)
        if config.git_stage:
            _git_add_best_effort(routing.repo_root, primary_path)
    else:
        state.log_path = ""

    if copy_path is not None:
        _atomic_write(copy_path, new_text)
        _cleanup_old_path(old_copy, copy_path)
        state.copy_path = str(copy_path)
    else:
        state.copy_path = ""


def _print_dry_run_preview(state: SessionState, config: Config) -> None:
    """``--dry-run``：只把渲染結果印到 stdout，完全不寫入磁碟。"""
    routing = _apply_routing(state, config, dry_run=True)
    if state.primary_skip_reason:
        _LOGGER.info("乾跑路由：正本略過（%s）", _primary_skip_label(state.primary_skip_reason))
    elif routing.write_primary:
        _LOGGER.info("乾跑路由：會寫正本（repo 可見度判定 %s）", state.visibility_reason)
    if not routing.write_primary and not routing.write_copy:
        if routing.excluded:
            reason = "cwd 命中 exclude_cwd_prefixes"
        elif state.primary_skip_reason:
            label = _primary_skip_label(state.primary_skip_reason)
            reason = f"公開 repo 防護略過正本（{label}）且 vault_copy_dir 為空字串（不寫副本）"
        else:
            reason = "vault_copy_dir 為空字串（不寫副本）且錨點不在 git repo 內"
        print(f"（{reason}，不會產生任何檔案）")
        return
    _resolve_title(state, config)
    print(_build_full_document(None, state, config), end="")


# ---------------------------------------------------------------------------
# sweep 輔助
# ---------------------------------------------------------------------------


def _peek_first_fields(
    transcript_path: Path, max_lines: int = 200
) -> tuple[str | None, str | None]:
    """掃 transcript 前 max_lines 行，找出第一個 timestamp 與第一個 cwd。

    sweep 用第一個 timestamp 套 ``.installed``／``--since`` 門檻，用第一個 cwd 當路由錨點。

    Raises:
        OSError: 檔案讀不到；由 sweep 記錄並略過這個 session。
    """
    ts_found: str | None = None
    cwd_found: str | None = None
    with transcript_path.open("r", encoding="utf-8", errors="replace") as f:
        for i, raw in enumerate(f):
            if i >= max_lines:
                break
            raw = raw.strip()
            if not raw:
                continue
            obj, error = _json_object(raw)
            if obj is None:
                _LOGGER.warning("sweep 預掃略過壞行（%s，第 %d 行，%s）", transcript_path, i + 1, error)
                continue
            if ts_found is None:
                ts = obj.get("timestamp")
                if isinstance(ts, str) and ts:
                    ts_found = ts
            if cwd_found is None:
                cwd = obj.get("cwd")
                if isinstance(cwd, str) and cwd:
                    cwd_found = cwd
            if ts_found is not None and cwd_found is not None:
                break
    return ts_found, cwd_found


# ---------------------------------------------------------------------------
# 事件處理核心
# ---------------------------------------------------------------------------


def _json_object(raw: str) -> tuple[dict[str, object] | None, str]:
    """把一行文字解析成 JSON 物件；壞 JSON 或非物件（``[1]``、``"x"``、``123``）回傳
    ``(None, 錯誤類型)``。

    H1：呼叫端一律比照壞行處理——只記行號與錯誤類型、略過、繼續，絕不把非物件值當 dict 用。
    """
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, type(exc).__name__
    if not isinstance(parsed, dict):
        return None, f"非物件 {type(parsed).__name__}"
    return parsed, ""


def _parse_transcript_lines(
    lines: list[str], session_id: str, logger: logging.Logger
) -> list[dict[str, object]]:
    """把新讀到的 transcript 行解析成 JSON 物件；壞行與非物件行都記一筆 WARNING 後略過。

    G3：log 只記 session、這批新行的第幾行與錯誤類型，絕不帶那一行的內容。
    """
    objs: list[dict[str, object]] = []
    for line_no, raw_line in enumerate(lines, 1):
        obj, error = _json_object(raw_line)
        if obj is None:
            logger.warning(
                "transcript 壞行略過（session=%s，本批第 %d 行，%s）", session_id, line_no, error
            )
            continue
        objs.append(obj)
    return objs


def _process_session_event(
    *,
    event: str,
    session_id: str,
    transcript_path: Path,
    cwd: Path | None,
    config: Config,
    logger: logging.Logger,
    last_assistant_message: str = "",
    end_reason: str = "",
    dry_run: bool = False,
) -> int:
    """單一 session 的處理核心，供 stop/session_end/sweep 每一筆/手動渲染共用。

    永遠回傳 0：非預期狀況寫進 logger 後照樣返回；取不到鎖時記 WARNING、什麼都不做。

    Args:
        cwd: 這次事件呼叫端提供的 cwd；``None`` 表示這次事件根本沒有 cwd 資訊
            （R9：絕不可以用 ``Path(".")`` 之類的佔位值冒充，那會被路由誤判）。
    """
    state_dir_path = Path(config.state_dir)
    lock_path = state_dir_path / ".lock"
    if not dry_run:
        if not guard_write_path(state_dir_path):
            return 0
        state_dir_path.mkdir(parents=True, exist_ok=True)
        if not acquire_lock(lock_path, config.lock_timeout_seconds, config.stale_lock_seconds):
            logger.warning("取得鎖逾時，略過本次事件（session=%s, event=%s）", session_id, event)
            return 0
    try:
        state = load_state(session_id, config)
        is_fresh = state is None
        if state is None:
            state = new_state(session_id, transcript_path, cwd)

        if transcript_path and transcript_path != Path("") and transcript_path.exists():
            lines, new_offset = read_new_lines(transcript_path, state.offset)
            objs = _parse_transcript_lines(lines, session_id, logger)
            if is_fresh and _looks_headless(objs, config):
                logger.info("headless session 略過（entrypoint 命中 skip 規則）：%s", session_id)
                return 0
            for obj in objs:
                try:
                    _apply_line(obj, state, config)
                except (KeyError, TypeError, AttributeError, ValueError) as exc:
                    # G3：例外訊息可能夾帶內容（例如 KeyError 的鍵），只記錯誤類型。
                    logger.warning(
                        "解析單行時發生例外，跳過該行（session=%s，%s）", session_id, type(exc).__name__
                    )
            state.offset = new_offset
        else:
            logger.warning("transcript 不存在或路徑為空（session=%s）：%s", session_id, transcript_path)
            if is_fresh:
                return 0

        if event in ("stop", "session_end") and cwd is not None:
            state.cwd = str(cwd)
        # R6：路由錨點固定用 transcript 裡第一筆帶 cwd 的行；只有 transcript 完全沒有
        # 任何 cwd 時，才退回這次事件呼叫端提供的 cwd（stdin 或 sweep 的最佳猜測）。
        if not state.routing_anchor_cwd and cwd is not None:
            state.routing_anchor_cwd = str(cwd)

        if event == "stop" and last_assistant_message:
            _apply_provisional(state, last_assistant_message, config)
        if event == "session_end":
            state.ended = True
            state.end_reason = end_reason or state.end_reason

        _resolve_outcome(state, config, event)

        if dry_run:
            _print_dry_run_preview(state, config)
        else:
            _ensure_installed_marker(config.state_dir)
            _write_outputs(state, config)
            save_state(state, config)
        return 0
    finally:
        if not dry_run:
            release_lock(lock_path)


def _read_payload(args: argparse.Namespace, logger: logging.Logger) -> dict[str, object] | None:
    """讀 hook 的 stdin JSON（或 ``--stdin-file``）；不是合法 JSON 物件回傳 ``None``。"""
    try:
        if args.stdin_file:
            raw = Path(args.stdin_file).read_bytes()
        else:
            raw = sys.stdin.buffer.read()
    except OSError as exc:
        logger.warning("讀取 stdin 失敗：%s（%s）", args.stdin_file or "<stdin>", type(exc).__name__)
        return None
    text = raw.decode("utf-8", errors="replace") if raw else ""
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        # G3：只記錯誤類型與位置（計數），不記 stdin 內容。
        logger.warning("stdin 不是合法 JSON（%s，第 %d 字元）", type(exc).__name__, exc.pos)
        return None
    if not isinstance(data, dict):  # H1：非物件 JSON 比照壞 stdin 處理
        logger.warning("stdin 不是 JSON 物件（%s），略過本次事件", type(data).__name__)
        return None
    return data


def _run_stop(args: argparse.Namespace, config: Config, logger: logging.Logger) -> int:
    """處理 Stop 事件：讀 stdin，增量解析 transcript 並重渲染。"""
    payload = _read_payload(args, logger)
    if payload is None:
        return 0
    session_id = str(payload.get("session_id") or "")
    if not _check_session_id(session_id, "stop", logger):
        return 0
    transcript_path = str(payload.get("transcript_path") or "")
    if not transcript_path:
        logger.warning("Stop 事件缺少 transcript_path")
        return 0
    return _process_session_event(
        event="stop",
        session_id=session_id,
        transcript_path=Path(transcript_path),
        cwd=_path_or_none(str(payload.get("cwd") or "")),
        config=config,
        logger=logger,
        last_assistant_message=str(payload.get("last_assistant_message") or ""),
        dry_run=args.dry_run,
    )


def _run_session_end(args: argparse.Namespace, config: Config, logger: logging.Logger) -> int:
    """處理 SessionEnd 事件：最後一次增量解析並寫下結局。"""
    payload = _read_payload(args, logger)
    if payload is None:
        return 0
    session_id = str(payload.get("session_id") or "")
    if not _check_session_id(session_id, "session_end", logger):
        return 0
    transcript_path = str(payload.get("transcript_path") or "")
    cwd = str(payload.get("cwd") or "")
    reason = str(payload.get("reason") or "other")
    if not transcript_path or not cwd:
        existing = load_state(session_id, config)
        if existing is not None:
            transcript_path = transcript_path or existing.transcript_path
            cwd = cwd or existing.cwd
    return _process_session_event(
        event="session_end",
        session_id=session_id,
        transcript_path=Path(transcript_path) if transcript_path else Path(""),
        cwd=_path_or_none(cwd),
        config=config,
        logger=logger,
        end_reason=reason,
        dry_run=args.dry_run,
    )


def _print_git_reminder(cwd: Path | None, config: Config) -> None:
    """SessionStart：若 cwd 在 git repo 內且有未 commit 的 agent-logs，印一行提醒。

    R9：沒有 cwd 資訊時直接跳過（``find_git_root(None)`` 一律回傳 ``None``），
    絕不猜測成行程目前工作目錄。
    """
    if not config.git_reminder or cwd is None:
        return
    git_root = find_git_root(cwd)
    if git_root is None:
        return
    try:
        result = subprocess.run(
            ["git", "-C", str(git_root), "status", "--porcelain", "--", "agent-logs"],
            capture_output=True,
            timeout=2,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return
    if result.returncode != 0:
        return
    lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
    if lines:
        print(f"agent-logs：本 repo 有 {len(lines)} 個紀錄檔尚未 commit，推送時記得一起帶上。")


def _spawn_sweep(config_path: str | None) -> None:
    """派一個分離的子行程執行 ``--event sweep``，不阻塞 SessionStart 本體。"""
    cmd = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--event", "sweep"]
    if config_path:
        cmd += ["--config", config_path]
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(  # noqa: S603（刻意分離子行程，見模組說明）
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )


def _run_session_start(args: argparse.Namespace, config: Config, logger: logging.Logger) -> int:
    """處理 SessionStart 事件：印 git 提醒、派（或直接跑）補掃。

    F4（2026-09-26 第 3 輪修正）：``--dry-run`` 時不寫 ``.installed``、不跑 git 提醒
    （``git status`` 本身就是子行程）、也不派生分離的 sweep 子行程，改在前景以乾跑模式
    跑一次 sweep，只把預覽印到 stdout。
    """
    payload = _read_payload(args, logger) or {}
    if args.dry_run:
        logger.info("乾跑：不寫 .installed、略過 git 提醒（需要派生 git 子行程），sweep 改在前景乾跑")
        return _run_sweep(args, config, logger)
    cwd_path = _path_or_none(str(payload.get("cwd") or ""))
    _ensure_installed_marker(config.state_dir)
    _print_git_reminder(cwd_path, config)
    if args.no_detach:
        _run_sweep(args, config, logger)
    else:
        _spawn_sweep(args.config)
    return 0


def _run_sweep(args: argparse.Namespace, config: Config, logger: logging.Logger) -> int:
    """補掃 projects_dir 下的 transcript：沒 state 的補建，過期未收尾的標記。

    F5（2026-09-26 第 3 輪修正）：路由錨點一律來自 transcript 本身（第一筆 cwd）；
    transcript 完全沒有 cwd 時傳 ``None``（R9：只寫副本、project 為 ``_no-repo``），絕不
    拿 ``projects_dir`` 或任何其他目錄代替——正式設定下 ``projects_dir`` 位在
    ``C:\\Users\\USER\\.claude`` 這個 git repo 之內，退回它就會把正本寫進那個 repo。
    """
    projects_dir = Path(config.projects_dir)
    if not projects_dir.exists():
        return 0
    since_cutoff = _parse_since(args.since, config.utc_offset_hours) if args.since else None
    installed = _read_installed_marker(config.state_dir)
    if installed is None and since_cutoff is None:
        if args.dry_run:
            logger.info("sweep（乾跑）：尚未有 .installed 標記；正式執行時只會建立標記，不回補既有 transcript。")
            return 0
        _ensure_installed_marker(config.state_dir)
        logger.info("sweep：首次執行，建立 .installed 標記，本次不回補既有 transcript。")
        return 0
    cutoff = since_cutoff if since_cutoff is not None else installed
    now = datetime.datetime.now(datetime.timezone.utc)
    for transcript_path in sorted(projects_dir.glob("*/*.jsonl")):
        try:
            mtime = datetime.datetime.fromtimestamp(
                transcript_path.stat().st_mtime, tz=datetime.timezone.utc
            )
        except OSError:
            continue
        if since_cutoff is None and (now - mtime).days > config.sweep_days:
            continue
        session_id = transcript_path.stem
        if not _check_session_id(session_id, "sweep", logger):
            continue
        has_state = _state_path(session_id, config).exists()
        try:
            first_ts, first_cwd = _retry_when_busy(
                functools.partial(_peek_first_fields, transcript_path)
            )
            if not has_state:
                first_seen = _parse_iso(first_ts)
                if cutoff is not None and (first_seen is None or first_seen < cutoff):
                    continue
            _process_session_event(
                event="sweep",
                session_id=session_id,
                transcript_path=transcript_path,
                cwd=_path_or_none(first_cwd),
                config=config,
                logger=logger,
                dry_run=args.dry_run,
            )
        except OSError as exc:
            # 這個 session 的 state 還沒存，下次補掃會從同一個位置重做；不可以讓一個
            # 被占用的檔案中斷後面所有 session。G3：只記錯誤類型與代碼。
            logger.warning(
                "sweep：檔案無法存取，略過這個 session，下次再補（session=%s，%s，errno=%s）",
                session_id, type(exc).__name__, exc.errno,
            )
    return 0


def _run_manual_render(args: argparse.Namespace, config: Config, logger: logging.Logger) -> int:
    """``--transcript`` 手動渲染模式：不經 hook stdin，直接指定 transcript/cwd/session-id。"""
    if not args.cwd or not args.session_id:
        logger.error("手動渲染模式需要同時提供 --cwd 與 --session-id")
        return 2
    if not _check_session_id(args.session_id, "manual", logger):
        return 0
    return _process_session_event(
        event="stop",
        session_id=args.session_id,
        transcript_path=Path(args.transcript),
        cwd=Path(args.cwd),
        config=config,
        logger=logger,
        dry_run=args.dry_run,
    )


# ---------------------------------------------------------------------------
# 記錄與 CLI 進入點
# ---------------------------------------------------------------------------


_LOG_HANDLER_NAME_PREFIX = "agentlog-"
_LOG_MAX_BYTES = 1_048_576
_LOG_BACKUP_COUNT = 3


def setup_logging(log_path: Path | None, verbose_stderr: bool) -> logging.Logger:
    """設定 ``agentlog`` logger：檔案通道（有 ``log_path`` 時）＋ stderr 通道（手動 CLI 模式）。

    只會取代自己先前掛上的 handler（名稱以 ``agentlog-`` 開頭），不動別人掛在同一個
    logger 上的 handler（例如測試用的 ``assertLogs``）。用完必須呼叫
    :func:`teardown_logging`（:func:`main` 透過 :func:`_logging_session` 保證），否則
    Windows 上開著的 log 檔會讓整個 state 目錄刪不掉（F6，2026-09-26 第 3 輪修正）。

    Args:
        log_path: 日誌檔路徑（``RotatingFileHandler``，1 MB × 3）；``None`` 代表不寫檔
            （``--dry-run`` 或設定無效時，診斷訊息只輸出到 stderr）。
        verbose_stderr: 是否額外加上 stderr 通道。

    Returns:
        設定好的 logger。
    """
    teardown_logging(_LOGGER)
    _LOGGER.setLevel(logging.INFO)
    _LOGGER.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(filename)s:%(lineno)d %(message)s")
    if log_path is not None and guard_write_path(log_path):
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                str(log_path),
                maxBytes=_LOG_MAX_BYTES,
                backupCount=_LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
        except OSError as exc:
            # 開不了 log 檔不能讓 hook 出錯；改在 stderr 留一行，至少讓問題看得到。
            sys.stderr.write(f"agentlog：無法開啟日誌檔 {log_path}：{exc}\n")
        else:
            file_handler.set_name(_LOG_HANDLER_NAME_PREFIX + "file")
            file_handler.setFormatter(formatter)
            _LOGGER.addHandler(file_handler)
    if verbose_stderr:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.set_name(_LOG_HANDLER_NAME_PREFIX + "stderr")
        stream_handler.setFormatter(formatter)
        _LOGGER.addHandler(stream_handler)
    return _LOGGER


def teardown_logging(logger: logging.Logger) -> None:
    """關閉並移除 :func:`setup_logging` 掛上的 handler；別人掛的 handler 原封不動。

    Args:
        logger: :func:`setup_logging` 回傳的 logger。
    """
    for handler in logger.handlers[:]:
        if (handler.get_name() or "").startswith(_LOG_HANDLER_NAME_PREFIX):
            logger.removeHandler(handler)
            handler.close()


@contextlib.contextmanager
def _logging_session(log_path: Path | None, verbose_stderr: bool) -> Iterator[logging.Logger]:
    """``with`` 區塊內提供設定好的 logger；離開時（含例外路徑）一定呼叫 :func:`teardown_logging`。"""
    logger = setup_logging(log_path, verbose_stderr)
    try:
        yield logger
    finally:
        teardown_logging(logger)


def build_arg_parser() -> argparse.ArgumentParser:
    """組出 CLI 參數解析器。"""
    parser = argparse.ArgumentParser(description="agent-logs：Claude Code session 決策紀錄產生器")
    parser.add_argument(
        "--event", choices=["stop", "session_end", "session_start", "sweep"], default=None
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--stdin-file", default=None)
    parser.add_argument("--config", default=None)
    parser.add_argument("--transcript", default=None)
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--session-id", default=None)
    parser.add_argument("--no-detach", action="store_true")
    parser.add_argument("--since", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI 進入點：永遠回傳 int（不主動 ``sys.exit``），方便測試直接呼叫。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except (AttributeError, ValueError):  # noqa: BLE001 -- 舊版或被替換的輸出串流沒有 reconfigure,沿用預設編碼即可
        pass

    args = build_arg_parser().parse_args(argv)

    if not args.transcript and not args.event:
        sys.stderr.write("agentlog: 需要 --event 或 --transcript 其中之一\n")
        return 2

    try:
        config = load_config(args.config)
    except AgentLogConfigError as exc:
        if args.config or os.environ.get("AGENTLOG_CONFIG"):
            # 使用者／測試明確指定了設定檔（--config 或 AGENTLOG_CONFIG），但檔案不存在或
            # 內容壞掉：絕不可以偷偷改用內建的正式路徑預設值（那會讓隔離測試或別人的自訂
            # 設定意外寫回這台機器的真實 state_dir）。安全作法是本次事件直接放棄。
            sys.stderr.write(f"指定的設定檔載入失敗，本次事件略過（不寫入任何檔案）：{exc}\n")
            return 0
        sys.stderr.write(f"預設設定檔損毀，改用內建預設值：{exc}\n")
        config = Config(**_DEFAULT_CONFIG)  # type: ignore[arg-type]

    if os.environ.get(config.skip_env) == "1":
        return 0
    entrypoint_env = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")
    if entrypoint_env and _is_skipped_entrypoint(entrypoint_env, config):
        return 0

    verbose_stderr = bool(args.dry_run or args.transcript or args.event == "sweep")
    path_problems = validate_path_config(config)
    if path_problems:
        # F3：路徑型設定是相對路徑時，任何寫入都可能落到行程目前工作目錄；連 state_dir
        # 本身都不可信，所以整個事件放棄，ERROR 只輸出到 stderr、不寫任何檔案。
        with _logging_session(None, verbose_stderr=True) as logger:
            logger.error("路徑型設定必須是絕對路徑，本次事件放棄、不寫入任何檔案：%s", "、".join(path_problems))
        return 0

    # F4：乾跑不寫 log 檔（連 state_dir 都不建立），診斷訊息只輸出到 stderr。
    log_path = None if args.dry_run else Path(config.state_dir) / "agentlog.log"
    with _logging_session(log_path, verbose_stderr) as logger:
        try:
            return _dispatch(args, config, logger)
        except Exception as exc:  # noqa: BLE001（頂層防護網：任何例外都吞下並記 log，見模組說明）
            # G3：只記錯誤類型與出錯位置（檔名、行號、原始碼行），不記例外訊息——
            # 訊息可能夾帶使用者或 Agent 的文字。
            frames = "".join(traceback.format_tb(exc.__traceback__)).rstrip()
            logger.error("agentlog 發生未預期例外：%s\n%s", type(exc).__name__, frames)
            return 0


def _dispatch(args: argparse.Namespace, config: Config, logger: logging.Logger) -> int:
    """依 CLI 參數把工作分派給對應的事件處理函式。"""
    if args.transcript:
        return _run_manual_render(args, config, logger)
    if args.event == "stop":
        return _run_stop(args, config, logger)
    if args.event == "session_end":
        return _run_session_end(args, config, logger)
    if args.event == "session_start":
        return _run_session_start(args, config, logger)
    if args.event == "sweep":
        return _run_sweep(args, config, logger)
    logger.error("未知事件：%s", args.event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
