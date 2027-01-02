"""記憶迴圈共用:路徑常數、回想判定 regex、frontmatter 解析、進度檔路徑、hook 的 log。

設計:C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-01-memory-loop.md
RECALL_RE 與 scripts\\health\\loop_telemetry.py 的同名常數必須相等(測試斷言),
hook 判定「該回想」與遙測 M8 用同一份定義。
CORRECTION_RE 必須與 scripts\\health\\loop_telemetry.py 的 M4_RE.pattern 相等(測試斷言)。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import mmap
import os
import re
import sys
from logging.handlers import RotatingFileHandler

MEMORY_DIR = os.environ.get("MEMORY_HOOK_MEMORY_DIR", r"D:\onedream\30-39 Resources\Claude Memory")
PROGRESS_DIR = os.environ.get("MEMORY_HOOK_PROGRESS_DIR", r"C:\Users\USER\.claude\progress")
LOG_PATH = os.environ.get("MEMORY_HOOK_LOG", r"C:\Users\USER\.claude\logs\memory-hooks.log")

RECALL_MARK = "〔記憶回想〕"
PROGRESS_MARK = "〔進度檔〕"
CORRECTION_MARK = "〔糾正捕捉〕"
# 使用者糾正或指出更好做法的用語(M4 糾正率與 recall_hook 共用),不加 IGNORECASE
CORRECTION_RE = "|".join([
    "不對", "錯了", "搞錯", "重來", "我說的是", "我是說", "不是這樣", "你沒有", "你又", "為什麼沒有", "沒照",
    "我(說|講)過", "跟你說過", "下次", "更好的(方法|做法)", "應該(要|先)", "不要再", "每次都", "你少(考慮|做)",
])
# 回想型提問:問「我以前寫過/決定過什麼」或要求沿用先前的格式。全形標點用 \u 跳脫(L306)。
# 刻意不收單獨的「之前/上次」:實測多半是同一對話內的指涉或「在那之前」。
RECALL_RE = (
    r"(用|參考|按照|照|沿用)(之前|上次|以前|先前)(那種|那個|的)?[^\uff0c,\u3002\n]{0,8}"
    r"(格式|方式|做法|寫法|模板|樣式|條列)"
    r"|(之前|上次|以前|先前)的?(session|對話|紀錄|記錄|討論|週報|報告)"
    r"|我(之前|以前|上次|先前)?(是不是|有沒有)[^\uff0c,\u3002\n]{0,6}(寫過|記過|說過|決定過|做過|存過|提過)"
    r"|我對[^\uff0c,\u3002\n]{1,20}的(看法|想法|立場)"
    r"|(上次|之前|以前|先前)(是)?(怎麼|如何)(決定|做|處理|設定|解決|寫)"
    r"|我[^\uff0c,\u3002\n]{0,12}做了(甚麼|什麼|啥)"
    r"|\d+/\d+[^\uff0c,\u3002\n]{0,10}做(了)?(甚麼|什麼|啥)"
    r"|上次(跑|做|測|寫|改)(了|到|的)"
)
PASTED_RE = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)
REMINDER_RE = re.compile(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", re.S)
# 子代理回報與背景任務通知會以 queued prompt 送進 UserPromptSubmit,不是使用者打的字
AUTOMATED_RE = re.compile(r"<(agent-message|task-notification)\b[^>]*>.*?</\1[^>]*>", re.S)
# vault 實體路徑(qmd 把空白換成 -)與 junction 路徑 .claude\projects\C--\memory 都算
INDEX_NAME = "MEMORY.md"
MEMORY_NAME_RE = re.compile(
    r"(?:Claude[ -]Memory|projects[\\/]+C--[\\/]+memory)[\\/]+([^\\/:*?\"<>|\r\n]+?\.md)\b", re.I)
FM_KEY_RE = re.compile(r"^(\s*)([A-Za-z_][\w-]*):\s*(.*)$")
STALE_DAYS = 90
# 依年齡判過期只適用會隨時間失效的事實型記憶;user/feedback 是偏好,只看 review_by
AGING_TYPES = {"project", "reference", ""}


def ages(fm: dict[str, str]) -> bool:
    """這則記憶會不會隨時間失效(metadata.type 是 project/reference 或沒寫)。"""
    return fm.get("type", "").strip().lower() in AGING_TYPES


def get_logger(name: str) -> logging.Logger:
    """取得寫入 memory-hooks.log 的 logger(只設定一次,不碰 root logger)。

    Args:
        name: logger 名稱。

    Returns:
        設定好 RotatingFileHandler 的 logger;log 目錄建不出來時只回傳沒有 handler 的 logger。
    """
    logger = logging.getLogger(f"memory_loop.{name}")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        handler = RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=2, encoding="utf-8")
    except OSError:
        return logger
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(filename)s:%(lineno)d %(message)s"
    ))
    logger.addHandler(handler)
    return logger


def read_stdin_json(raw_bytes: bytes | None = None) -> dict:
    """讀 hook 的 stdin JSON;不是 JSON 物件就回空 dict(hook 一律 fail-open)。

    Args:
        raw_bytes: 呼叫端已經讀出的 stdin 內容;None 表示由這裡讀。

    Returns:
        解析後的 dict,失敗時為空 dict。
    """
    data_bytes = sys.stdin.buffer.read() if raw_bytes is None else raw_bytes
    raw = data_bytes.decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def emit_context(event: str, text: str) -> None:
    """以 hookSpecificOutput.additionalContext 輸出一段 context。

    Args:
        event: hook 事件名稱(例如 PostToolUse)。
        text: 要加進 context 的文字。
    """
    out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


def clean_prompt(text: str) -> str:
    """剝掉貼上區塊、system-reminder、子代理回報與任務通知,只留使用者自己打的字。

    Args:
        text: 原始訊息。

    Returns:
        清理後的文字。
    """
    return AUTOMATED_RE.sub("", REMINDER_RE.sub("", PASTED_RE.sub("", text or "")))


def _unquote(value: str) -> str:
    value = value.strip()
    if " #" in value and not value.startswith(("'", '"')):
        value = value.split(" #", 1)[0].rstrip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def parse_frontmatter(text: str) -> dict[str, str]:
    """解析 frontmatter 的 `key: value`;`metadata:` 底下一層縮排的鍵攤平到同一層(頂層優先)。

    Args:
        text: 筆記全文。

    Returns:
        鍵值 dict;沒有 frontmatter 時為空 dict。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    top: dict[str, str] = {}
    nested: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = FM_KEY_RE.match(line)
        if not m:
            continue
        indent, key, value = m.groups()
        (nested if indent else top)[key] = _unquote(value)
    return {**nested, **top}


def parse_date(value: str | None) -> dt.date | None:
    """取字串開頭的 YYYY-MM-DD;格式不對回 None。"""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", (value or "").strip())
    if not m:
        return None
    try:
        return dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def verified_date(fm: dict[str, str]) -> dt.date | None:
    """查證日:優先 verified_at,沒有就用 updated。"""
    return parse_date(fm.get("verified_at")) or parse_date(fm.get("updated"))


def wikilink_target(value: str | None) -> str | None:
    """`[[slug]]` 或 `[[slug|別名]]` → slug;不是 wikilink 就原樣去空白回傳。"""
    if not value:
        return None
    m = re.search(r"\[\[([^\]|#]+)", value)
    target = (m.group(1) if m else value).strip()
    return target or None


def read_note(path: str) -> str | None:
    """讀筆記全文;讀不到回 None。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except OSError:
        return None


def memory_names(text: str) -> list[str]:
    """從任意字串抽出 Claude Memory 資料夾底下的筆記檔名(去重、保序)。

    qmd 的路徑把空白換成 -,所以 `Claude-Memory/` 與 `Claude Memory\\` 都算。
    子資料夾(例如 agent-logs)不算:檔名前一段必須正好是 Claude Memory。
    MEMORY.md 與 `_` 開頭的體檢檔不是記憶筆記,也不算(與 memory_index.load_notes 同一判準)。
    """
    seen: list[str] = []
    for m in MEMORY_NAME_RE.finditer(text or ""):
        name = m.group(1)
        if name == INDEX_NAME or name.startswith("_"):
            continue
        if name not in seen:
            seen.append(name)
    return seen


def progress_path(cwd: str, session_id: str = "") -> str:
    """進度檔路徑:`<PROGRESS_DIR>\\<slug>-<hash8>[-<session 前 8 碼>].md`。

    Args:
        cwd: hook stdin 的 cwd。
        session_id: 給了就是這個 session 專屬的檔;不給是舊制、整個資料夾共用的檔。

    Returns:
        進度檔絕對路徑(不保證存在)。
    """
    norm = os.path.normcase(os.path.normpath(cwd or "."))
    slug = re.sub(r"[^A-Za-z0-9]+", "-", cwd or "").strip("-")[-60:] or "root"
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:8]
    sid = re.sub(r"[^A-Za-z0-9]", "", session_id)[:8]
    return os.path.join(PROGRESS_DIR, f"{slug}-{digest}{'-' + sid if sid else ''}.md")


def progress_files(cwd: str) -> list[str]:
    """這個工作目錄的所有進度檔(舊制共用檔與各 session 專屬檔),新的在前。"""
    stem = os.path.basename(progress_path(cwd))[:-len(".md")].lower()
    try:
        names = os.listdir(PROGRESS_DIR)
    except OSError:
        return []
    found: list[tuple[float, str]] = []
    for name in names:
        if not re.fullmatch(re.escape(stem) + r"(-[a-z0-9]{1,8})?\.md", name.lower()):
            continue
        path = os.path.join(PROGRESS_DIR, name)
        try:
            found.append((os.path.getmtime(path), path))
        except OSError:
            continue  # 列檔之後被刪掉
    return [p for _, p in sorted(found, reverse=True)]


def _progress_ref_re() -> re.Pattern[str]:
    """比對指令或路徑裡對 PROGRESS_DIR 底下 .md 的引用(斜線方向、大小寫、Git Bash 的 /c/ 都算)。"""
    drive, rest = os.path.splitdrive(PROGRESS_DIR)
    parts = [re.escape(p) for p in re.split(r"[\\/]+", rest) if p]
    head = f"(?:{re.escape(drive)}|/{re.escape(drive[0])})" if drive else ""
    return re.compile(head + r"[\\/]+" + r"[\\/]+".join(parts)
        + r"[\\/]+([^\\/:*?\"'<>|\s]+\.md)\b", re.I)


QUOTED_RE = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"")
# 進度檔路徑緊接在這些寫法後面才算寫入;`cat 進度檔 2>/dev/null`、`cat 進度檔 | tee 別的檔` 都是讀
WRITE_TO_RE = re.compile(
    r"(?:>|\bWriteAll\w*\(|\b(?:sed\s+-i|tee|Set-Content|Add-Content|Out-File)\b[^()]*)\s*$", re.I)
ASSIGN_RE = re.compile(r"(?:^|[\s;(])\$?([A-Za-z_]\w*)\s*=\s*(?:Path\(\s*)?r?$")


def _writes_to(command: str, start: int, end: int) -> bool:
    """shell 指令是不是寫入 command[start:end] 那個路徑(直接當目標,或先存進變數再寫)。

    判不出來就當成沒寫:代價只是改列清單,不會把別件工作的進度送進來。
    """
    before = command[:start]
    if before[-1:] in ("'", '"'):
        before = before[:-1]
    segment = re.split(r"[;|&\n]", QUOTED_RE.sub("", before))[-1]
    if WRITE_TO_RE.search(segment):
        return True
    if re.search(r"\bopen\(\s*r?$", before):
        return bool(re.match(r"[^,\n]*,\s*['\"][wa]", command[start:]))
    assigned = ASSIGN_RE.search(before)
    if not assigned:
        return False
    var = re.escape(assigned.group(1))
    after = command[end + (command[end:end + 1] in ("'", '"')):]  # 跳過路徑的結尾引號,免得引號配對錯位
    rest = re.sub(r"'[^'\n]*'", "''", after)
    return bool(re.search(
        r"(?:>\s*|\b(?:sed\s+-i|tee|Set-Content|Add-Content|Out-File)\b[^;|&\n]*?"
        r"|\bWriteAll\w*\(\s*)"
        rf"[\"']?\$\{{?{var}\b|\b{var}\.write_\w+\(", rest, re.I)
        or re.search(rf"\bopen\(\s*{var}\s*,\s*['\"][wa]", after))


def owned_progress(transcript_path: str) -> str | None:
    """這個 session 自己最後寫過、而且還在的進度檔;沒寫過回 None。

    以對話紀錄為準而不是 session_id:分叉或續接會換 session_id,但舊紀錄會一起帶過去。
    對話紀錄可能有上百 MB:整份只用正規式掃一次,再從後往前只解析提到進度檔的工具呼叫。

    Args:
        transcript_path: hook stdin 的 transcript_path。

    Returns:
        進度檔絕對路徑,或 None。
    """
    mention = re.compile(
        re.escape(os.path.basename(PROGRESS_DIR)).encode("utf-8")
        + rb"[\\/]+[^\\/\"'\s]+\.md", re.I)
    try:
        existing = {n.lower(): n for n in os.listdir(PROGRESS_DIR) if n.lower().endswith(".md")}
        if not existing:
            return None
        ref = _progress_ref_re()
        with open(transcript_path, "rb") as f, \
                mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            done_from = len(mm)  # 這個位置之後的行都看過了
            for pos in reversed([m.start() for m in mention.finditer(mm)]):
                if pos >= done_from:
                    continue
                done_from = mm.rfind(b"\n", 0, pos) + 1
                stop = mm.find(b"\n", pos)
                stop = stop if stop >= 0 else len(mm)
                if mm.find(b'"tool_use"', done_from, stop) < 0:
                    continue
                for name in reversed(_written_progress(mm[done_from:stop], ref)):
                    if name.lower() in existing:
                        return os.path.join(PROGRESS_DIR, existing[name.lower()])
    except (OSError, ValueError):  # ValueError:空檔不能 mmap
        return None
    return None


def _written_progress(raw: bytes, ref: re.Pattern[str]) -> list[str]:
    """transcript 一行裡,主線工具呼叫寫過的進度檔檔名。"""
    try:
        obj = json.loads(raw)
    except ValueError:
        return []
    if (not isinstance(obj, dict) or obj.get("type") != "assistant"
            or obj.get("isSidechain") is True):
        return []
    message = obj.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    out: list[str] = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        tool_input = block.get("input")
        if not isinstance(tool_input, dict):
            continue
        if block.get("name") in ("Write", "Edit"):
            m = ref.fullmatch(str(tool_input.get("file_path") or ""))
            out += [m.group(1)] if m else []
        elif block.get("name") in ("Bash", "PowerShell"):
            command = str(tool_input.get("command") or "")
            out += [m.group(1) for m in ref.finditer(command)
                    if _writes_to(command, m.start(), m.end())]
    return out


def read_progress(path: str) -> str:
    """讀進度檔;壞掉的位元組換成替代字元(不能因為一個壞字元就整段不送),讀不到回空字串。"""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def progress_goal(path: str, limit: int = 80) -> str:
    """進度檔的一行摘要:`## 目標` 底下第一行,沒有就取第一個非空行。"""
    lines = [ln.strip() for ln in read_progress(path).splitlines()]
    start = lines.index("## 目標") + 1 if "## 目標" in lines else 0
    first = next((ln for ln in lines[start:] if ln), "")
    return first.lstrip("#- ")[:limit]
