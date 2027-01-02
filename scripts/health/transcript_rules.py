"""事後檢查:從對話紀錄找出違反規則的地方(CLAUDE.md、10-dispatch、agents 裡寫得出判準的條文)。

用法: python -X utf8 transcript_rules.py [--days 14] [--projects-dir DIR] [--show 3] [--json]
只讀對話紀錄,不寫檔、不擋任何動作。每條規則印「違規數 / 檢查過的次數」與所在檔案行號。
這是事後檢查:它抓得到違規,但不會在當下提醒模型,所以抓得到不等於原文可以刪。
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_telemetry import iter_lines, result_text, text_blocks, tool_results, tool_uses

PROJECTS: str = r"C:\Users\USER\.claude\projects"
RULES: dict[str, str] = {
    "tilde": "指令或最後回覆用了 ~ 開頭的路徑(CLAUDE.md 第 1 條)",
    "parallel": "同時在跑的子代理超過 3 個(CLAUDE.md 第 2 條)",
    "verifier-model": "派 verifier 時指定了 sonnet 以外的模型(CLAUDE.md 第 3 條)",
    "marker-long": "推播概要超過 60 字(CLAUDE.md 第 8 條)",
    "marker-place": "推播標記不在最後一行(CLAUDE.md 第 8 條)",
    "webfetch": "沒有先用 firecrawl 就用 WebFetch(CLAUDE.md 工具路由)",
    "attempt": "派工單第一行沒寫第幾次嘗試(10-dispatch §2 第 4 條)",
    "same-prompt": "把一字不差的派工單重派一次(10-dispatch §6)",
    "plan-card": "動工(改檔或派工)前沒有輸出計畫卡(CLAUDE.md 第 12 條)",
    "order-parts": "實作或驗收派工單缺驗收條件(10-dispatch §7)",
    "session-check": "第一次改專案檔案前沒查平行對話(CLAUDE.md 第 10 條)",
    "hx-first": "指令報錯後,下一步直接搜尋而沒有先跑 hx(CLAUDE.md 第 4 條)",
    "ci-watch": "gh pr checks --watch 後面接 head 或 grep(L300)",
    "ruff-fix": "ruff --fix 沒有排除 RUF100,會刪掉 noqa 的原因(L387)",
    "wsl-var": "wsl … bash -c 裡的 $ 變數會先被外層展開(L388)",
    "report-lines": "子代理回報超過行數上限(30 共同格式、agents)",
    "report-tail": "子代理回報缺結尾節(30 共同格式、agents)",
    "verdict-line": "verifier 回報第一行不是 VERDICT(agents\\verifier.md)",
}
# 只檢查自己定義的 agent;內建的 Explore、general-purpose 沒有這些格式
REPORT_LIMIT: dict[str, int] = {"scout": 30, "implementer": 30, "code-test": 30, "verifier": 45}
TAIL_SECTIONS: dict[str, tuple[str, ...]] = {
    "scout": ("未完成", "範圍外"), "implementer": ("設計決策", "未完成", "範圍外")}
OWN_AGENTS: frozenset[str] = frozenset({*REPORT_LIMIT, "codex", "agy"})
MAX_PARALLEL: int = 3
MARKER_MAX: int = 60
# 只認「~/」或「~\」開頭的路徑;~50%、~3 個這種約略數字不算
TILDE: re.Pattern[str] = re.compile(r"(?:^|[\s\"'`(=])~[\\/][\w.]")
CODE_SPAN: re.Pattern[str] = re.compile(r"```.*?```|`[^`\n]*`", re.S)
MARKER: re.Pattern[str] = re.compile(r"^〔推播〕(.*)$", re.M)
ATTEMPT: re.Pattern[str] = re.compile(r"第\s*\d+\s*次嘗試")
# 遠端 Linux、Mac 與 WSL 的 ~ 是合法寫法
REMOTE: re.Pattern[str] = re.compile(r"\b(?:ssh|scp|rsync|sftp|wsl|pscp|plink)\b")
PLAN_CARD: re.Pattern[str] = re.compile(r"【(?:派工)?計畫(?:\s*v\d+)?】|【派工計畫")
CI_WATCH: re.Pattern[str] = re.compile(r"gh pr checks[^\n;&|]*--watch[^\n;&|]*\|\s*(?:head|grep)\b")
RUFF_FIX: re.Pattern[str] = re.compile(r"\bruff\b(?:\s+check)?\s[^\n;&|]*--fix\b[^\n;&|]*")
WSL_VAR: re.Pattern[str] = re.compile(
    r"\bwsl(?:\.exe)?\s[^\n]*bash\s+-l?c\s+(?:\"[^\"\n]*(?<!\\)\$\w|'[^'\n]*\$\w)")
FAILURE: re.Pattern[str] = re.compile(
    r"^Traceback \(most recent|^FAILED |^\w*Error: |error TS\d+", re.M)
SEARCH: re.Pattern[str] = re.compile(
    r"\s*(?:cd [^;&\n]+(?:;|&&)\s*)?(?:rg\s|find\s|grep\s+-\w*r)")
EDITS: frozenset[str] = frozenset({"Edit", "Write", "NotebookEdit"})
# 暫存、記憶、進度檔不算動工(和 hooks\\plan_card_hook.py 一致)
SIDE_FILES: re.Pattern[str] = re.compile(
    r"\\AppData\\Local\\Temp\\|\\scratchpad\\|\\memory\\|\\Claude Memory\\"
    r"|\\progress\\|\\agent-logs\\", re.I)
# 子代理的紀錄中斷超過這麼久,就當成已經停了、之後又被叫醒
IDLE_GAP: float = 900.0


@dataclass
class Tally:
    """每條規則的檢查次數與違規位置。"""

    checked: collections.Counter[str] = field(default_factory=collections.Counter)
    hits: dict[str, list[str]] = field(default_factory=lambda: collections.defaultdict(list))

    def add(self, rule: str, bad: bool, where: str) -> None:
        """記一次檢查;bad 為真時連位置一起記。"""
        self.checked[rule] += 1
        if bad:
            self.hits[rule].append(where)


def check_final(text: str, where: str, tally: Tally) -> None:
    """檢查一則最後回覆:~ 路徑、推播標記的長度與位置。"""
    tally.add("tilde", bool(TILDE.search(CODE_SPAN.sub(" ", text))), where)
    marks = list(MARKER.finditer(text))
    if not marks:
        return
    last = marks[-1]
    body = last.group(1).strip().lstrip("✅❌💬⏳️ ")
    tally.add("marker-long", len(body) > MARKER_MAX, where)
    tally.add("marker-place", bool(text[last.end():].strip()), where)


def check_dispatch(inp: dict, seen: set[tuple[str, str]], where: str, tally: Tally) -> None:
    """檢查一次派工:模型、嘗試次數、有沒有原封不動重派。"""
    kind = str(inp.get("subagent_type") or "")
    prompt = str(inp.get("prompt") or "")
    model = str(inp.get("model") or "").lower()
    if kind == "verifier":
        tally.add("verifier-model", model not in ("", "sonnet"), where)
    if kind not in OWN_AGENTS:
        return
    first = next((ln for ln in prompt.splitlines() if ln.strip()), "")
    tally.add("attempt", not ATTEMPT.search(first), where)
    key = (kind, " ".join(prompt.split()))
    tally.add("same-prompt", key in seen, where)
    seen.add(key)
    if kind in ("implementer", "codex", "agy", "verifier"):
        tally.add("order-parts", "驗收" not in prompt, where)


def check_command(command: str, where: str, tally: Tally) -> None:
    """檢查一條指令裡的已知寫法錯誤;heredoc 與 here-string 裡的文字只是內容,不看。"""
    command = re.split(r"<<|@['\"]", command)[0]
    if "gh pr checks" in command:
        tally.add("ci-watch", bool(CI_WATCH.search(command)), where)
    fixes = RUFF_FIX.findall(command)
    if fixes:
        tally.add("ruff-fix", any("RUF100" not in fix for fix in fixes), where)
    if re.search(r"\bwsl(?:\.exe)?\s[^\n]*bash\s+-l?c\b", command):
        tally.add("wsl-var", bool(WSL_VAR.search(command)), where)


class MainScan:
    """逐行掃一份主對話,累計各規則的結果。"""

    def __init__(self, path: str, tally: Tally) -> None:
        """準備一份紀錄檔的掃描狀態。"""
        self.path, self.tally = path, tally
        self.prompts: set[tuple[str, str]] = set()
        self.used_firecrawl = False
        self.final: tuple[str, str] | None = None
        self.planned = self.asked_sessions = self.edited = False
        self.started = True  # 看到使用者交代工作才開始算
        self.failed = False

    def flush(self) -> None:
        """一輪結束,檢查那一輪最後的回覆。"""
        if self.final:
            check_final(*self.final, self.tally)
        self.final = None

    def tool_use(self, use: dict, where: str) -> None:
        """處理一次工具呼叫。"""
        name, inp = str(use.get("name")), use.get("input") or {}
        if self.failed and name in ("Grep", "Glob", "Bash", "PowerShell"):
            searching = SEARCH.match(str(inp.get("command") or ""))
            self.tally.add("hx-first", name in ("Grep", "Glob") or bool(searching), where)
        self.failed = False
        if name in ("Bash", "PowerShell"):
            command = str(inp.get("command") or "")
            self.used_firecrawl |= "firecrawl" in command
            # 引號與 heredoc 裡的文字可能只是內容,只看指令第一行
            if not REMOTE.search(command):
                self.tally.add("tilde", bool(TILDE.search(command.split("\n")[0])), where)
            check_command(command, where, self.tally)
        elif name == "Skill":
            self.used_firecrawl |= "firecrawl" in str(inp.get("skill"))
        elif name == "WebFetch":
            self.tally.add("webfetch", not self.used_firecrawl, where)
        elif name in ("Agent", "Task"):
            check_dispatch(inp, self.prompts, where, self.tally)
            # 只派 scout 查資料是問答,不用出卡;之後真的改檔時再算
            if inp.get("subagent_type") in OWN_AGENTS - {"scout"}:
                self.start(where)
        elif name in EDITS and not SIDE_FILES.search(str(inp.get("file_path")).replace("/", "\\")):
            self.start(where)
        elif name.endswith("list_sessions"):
            self.asked_sessions = True

    def start(self, where: str) -> None:
        """每件工作第一次改檔或派工時,看有沒有先出計畫卡。"""
        if not self.started:
            self.tally.add("plan-card", not self.planned, where)
            self.started = True

    def new_task(self, obj: dict) -> None:
        """使用者交代新工作就重新算;「繼續」這類短訊息視為同一件。"""
        text = "".join(text_blocks((obj.get("message") or {}).get("content")))
        if (obj.get("origin") or {}).get("kind") == "human" and len(text.strip()) >= 15:
            self.planned = self.started = False

    def first_edit(self, obj: dict, use: dict, where: str) -> None:
        """桌面版對話第一次改專案裡的檔時,看之前查過平行對話沒有。"""
        cwd = str(obj.get("cwd") or "").replace("/", "\\").lower()
        target = str((use.get("input") or {}).get("file_path") or "").replace("/", "\\").lower()
        if (self.edited or use.get("name") not in EDITS or obj.get("entrypoint") != "claude-desktop"
                or not cwd or "\\.claude" in cwd or len(cwd) <= 3
                or not target.startswith(cwd.rstrip("\\") + "\\")):
            return
        self.edited = True
        self.tally.add("session-check", not self.asked_sessions, where)

    def run(self, cutoff: float) -> None:
        """掃完整份檔;cutoff 之前的列跳過。"""
        for number, obj in iter_lines(self.path):
            if obj.get("isSidechain") or _epoch(obj) < cutoff:
                continue
            where = f"{self.path}:{number}"
            if obj.get("type") == "user":
                results = tool_results(obj)
                if not results:
                    self.flush()
                    self.new_task(obj)
                self.failed = any(FAILURE.search(result_text(r)) for r in results)
            elif obj.get("type") == "assistant":
                for use in tool_uses(obj):
                    self.first_edit(obj, use, where)
                    self.tool_use(use, where)
                text = "\n".join(text_blocks((obj.get("message") or {}).get("content")))
                self.planned |= bool(PLAN_CARD.search(text))
                if text.strip():
                    self.final = (text, where)
        self.flush()


def _epoch(obj: dict) -> float:
    """把紀錄列的時間轉成秒;沒有時間的列當成最新。"""
    stamp = obj.get("timestamp")
    if not isinstance(stamp, str):
        return float("inf")
    try:
        parsed = time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return float("inf")
    return time.mktime(parsed) - time.timezone


def last_report(path: str) -> tuple[str, int]:
    """取出子代理用 SubagentHandback 交回的最後一份回報與行號;沒交過就回空字串。

    被中斷的子代理最後一句只是中途的話,不是回報,所以不拿來檢查。
    """
    text, line = "", 0
    for number, obj in iter_lines(path):
        for use in tool_uses(obj) if obj.get("type") == "assistant" else []:
            if use.get("name") == "SubagentHandback":
                text, line = str((use.get("input") or {}).get("message") or ""), number
    return text, line


def active_spans(path: str) -> list[tuple[float, float]]:
    """一個子代理實際在跑的時段;中間停很久再被叫醒的拆成兩段。"""
    spans: list[tuple[float, float]] = []
    for _, obj in iter_lines(path):
        now = _epoch(obj)
        if now == float("inf"):
            continue
        if spans and now - spans[-1][1] <= IDLE_GAP:
            spans[-1] = (spans[-1][0], max(now, spans[-1][1]))
        else:
            spans.append((now, now))
    return spans


def check_parallel(paths: list[str], tally: Tally) -> None:
    """每個子代理開始跑的那一刻,同一個對話裡有幾個在跑。"""
    spans = [(start, end, path) for path in paths for start, end in active_spans(path)]
    for start, _, path in spans:
        running = {p for s, e, p in spans if s <= start < e or p == path}
        tally.add("parallel", len(running) > MAX_PARALLEL, f"{path}:1")


def check_report(kind: str, text: str, where: str, tally: Tally) -> None:
    """檢查一份子代理回報的行數、第一行與結尾節。"""
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    if kind not in REPORT_LIMIT or not lines:
        return
    tally.add("report-lines", len(lines) > REPORT_LIMIT[kind], where)
    if kind == "verifier":
        tally.add("verdict-line", not lines[0].lstrip("*# `").startswith("VERDICT:"), where)
    if kind in TAIL_SECTIONS:
        missing = [s for s in TAIL_SECTIONS[kind] if s not in text]
        tally.add("report-tail", bool(missing), where)


def agent_files(root: str, cutoff: float) -> Iterator[tuple[str, str]]:
    """列出期間內子代理的(種類, 紀錄檔)。"""
    for meta in glob.glob(os.path.join(root, "*", "*", "subagents", "agent-*.meta.json")):
        path = meta[: -len(".meta.json")] + ".jsonl"
        if not os.path.isfile(path) or os.path.getmtime(path) < cutoff:
            continue
        try:
            with open(meta, encoding="utf-8") as handle:
                kind = str(json.load(handle).get("agentType") or "")
        except (OSError, ValueError):
            continue
        yield kind, path


def scan(root: str, cutoff: float) -> Tally:
    """掃整個紀錄資料夾。

    Args:
        root: projects 資料夾。
        cutoff: 只看這個時間(epoch 秒)之後的紀錄。

    Returns:
        各規則的檢查次數與違規位置。
    """
    tally = Tally()
    for path in glob.glob(os.path.join(root, "*", "*.jsonl")):
        if os.path.getmtime(path) >= cutoff:
            MainScan(path, tally).run(cutoff)
    families: dict[str, list[str]] = collections.defaultdict(list)
    for kind, path in agent_files(root, cutoff):
        families[os.path.dirname(path)].append(path)
        if kind in REPORT_LIMIT:
            text, line = last_report(path)
            check_report(kind, text, f"{path}:{line}", tally)
    for paths in families.values():
        check_parallel(paths, tally)
    return tally


def main(argv: list[str] | None = None) -> int:
    """命令列進入點;找到違規回 1,沒有回 0。"""
    parser = argparse.ArgumentParser(description="從對話紀錄找出違反規則的地方")
    parser.add_argument("--days", type=float, default=14)
    parser.add_argument("--projects-dir", default=PROJECTS)
    parser.add_argument("--show", type=int, default=2, help="每條規則列出幾個位置")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    tally = scan(args.projects_dir, time.time() - args.days * 86400)
    if args.json:
        rows = {r: {"checked": tally.checked[r], "hits": tally.hits.get(r, [])} for r in RULES}
        print(json.dumps(rows, ensure_ascii=False))
        return 1 if tally.hits else 0
    for rule, title in RULES.items():
        found = tally.hits.get(rule, [])
        print(f"{len(found):>4} / {tally.checked[rule]:<6} {rule:<15} {title}")
        for where in found[-args.show:] if args.show else []:
            print(f"       {where}")
    return 1 if tally.hits else 0


if __name__ == "__main__":
    sys.exit(main())
