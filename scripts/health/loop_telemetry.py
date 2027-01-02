"""E3 loop 遙測:從主 transcript 逐週量 M1–M7。

設計:C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-01-loop-eval.md(E3 節)。
用法:python -X utf8 loop_telemetry.py --since 2026-10-14 [--until YYYY-MM-DD]
      [--projects GLOB] [--out DIR]
輸出:<out>\\loop-telemetry-<今天>.md 與 .json。json 是持久基準(transcript 會被清除)。
"""
import argparse, datetime as dt, glob, json, os, re, statistics, sys
from collections.abc import Iterator

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from usage_scan import USAGE_KEYS  # noqa: E402

CLAUDE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_PROJECTS = os.path.join(CLAUDE_DIR, "projects", "*", "*.jsonl")
DEFAULT_OUT = os.path.join(CLAUDE_DIR, "docs", "metrics")

SELF_TOOLS = {"Bash", "PowerShell", "Edit", "Write", "NotebookEdit"}
EDIT_TOOLS = {"Edit", "Write", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}
AGENT_TOOLS = {"Agent", "Task"}
CHECK_AGENTS = {"verifier", "code-test"}
CODE_EXT = {
    ".py", ".ps1", ".psm1", ".js", ".ts", ".tsx", ".kt", ".java", ".go", ".rs", ".cs", ".sh"}
# M2「檢查」= 跑測試/靜態檢查,或實際執行程式(鐵律 3:「跑過相關測試或實際執行一次」)。
TEST_RE = re.compile(
    r"pytest|unittest|Invoke-Pester|\.Tests\.ps1|quality-gate|npm (run )?test"
    r"|gradlew?\S* test|go test|cargo test|ruff|mypy|tsc|--selftest|test\w*\.ps1")
EXEC_RE = re.compile(
    # (?<!\.):副檔名不算直譯器,否則「sed -i … cli.py app/config.py」的 .py 會被當成 py 指令
    r"(?:python[\d.]*(?:\.exe)?|(?<!\.)\b(?:py|node|pwsh|powershell|bash|sh|dotnet"
    r"|go|cargo|java))\b[^|;&\n]*?"
    r"(?:\S+\.(?:py|js|mjs|ts|ps1|sh|kts?)\b|\s-[cm]\s|\s(?:run|build|test)\b)"
    r"|gradlew\S*\s|\./\S+\.sh\b|&\s*['\"]?\S+\.ps1|-File\s")
SCRATCH_RE = re.compile(r"[\\/]scratchpad[\\/]|[\\/]appdata[\\/]local[\\/]temp[\\/]", re.I)
M3_RE = r"要不要我|需要我(繼續|幫)|接下來(可以|要不要)|是否(要|需要)我|要不要[^,，。\n]{0,30}[?？]"  # ，=全形逗號 ？=全形問號
M3_EXEMPT_RE = r"〔推播〕(💬|❌)"
COMPACT_PREFIX = "This session is being continued from a previous conversation"
# M4_RE 的字串必須與 hooks\memory\memory_common.CORRECTION_RE 完全相等(測試斷言);改一邊就要改另一邊。
M4_RE = re.compile(
    r"不對|錯了|搞錯|重來|我說的是|我是說|不是這樣|你沒有|你又|為什麼沒有|沒照"
    r"|我(說|講)過|跟你說過|下次|更好的(方法|做法)|應該(要|先)|不要再|每次都|你少(考慮|做)"
)
SCHEDULE_PROMPT = os.path.join(CLAUDE_DIR, "scripts", "daily-vault-review-prompt.md")
# M8/M9(設計:docs\designs\2026-12-01-memory-loop.md)。
# RECALL_RE 必須與 hooks\memory\memory_common.py 同字串(測試斷言)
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
RECALL_MARK = "〔記憶回想〕"
VAULT_RE = re.compile(r"onedream|Claude Memory|claude-memory|\\memory\\|/memory/", re.I)
VAULT_TOOLS = {"Grep", "Glob", "Read", "Bash", "PowerShell", "Agent", "Task"}
PROGRESS_RE = re.compile(r"\.claude[\\/]progress[\\/][^\\/]+\.md$", re.I)
PASTED_RE = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)
REMINDER_RE = re.compile(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", re.S)
# 子代理回報與背景任務通知會以 queued prompt 進回合,不是使用者打的字
AUTOMATED_RE = re.compile(r"<(agent-message|task-notification)\b[^>]*>.*?</\1[^>]*>", re.S)
M9_MIN_DISPATCH = 20
HOOK_OUTPUT_TYPES = {"hook_success", "hook_additional_context"}
VERDICT_RE = re.compile(r"^\s*VERDICT:\s*(PASS|FAIL)", re.M)
AGENT_ID_RE = re.compile(r"agentId:\s*([A-Za-z0-9]+)")
HANDBACK_ID_RE = re.compile(
    r'<task-id>([A-Za-z0-9]+)</task-id>|agent-message from="([A-Za-z0-9]+)"')
SCRIPT_RE = re.compile(r"[^\\/\s\"']+\.(?:ps1|py)")
METRICS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9")


def iter_lines(path: str) -> Iterator[tuple[int, dict]]:
    """逐行讀 JSONL,附 1 起算行號(樣本要 path:line,usage_scan.read_jsonl 不給行號)。"""
    with open(path, encoding="utf8", errors="ignore") as fh:
        for no, line in enumerate(fh, 1):
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if isinstance(o, dict):
                yield no, o


def parse_ts(ts: object) -> dt.datetime | None:
    """解析 ISO 時間字串;格式不對回 None。"""
    try:
        return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def iso_week(d: dt.date) -> str:
    """回傳 ISO 週字串,例如 2026-W50。"""
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def content_of(o: dict) -> object:
    """取出訊息的 content 欄位。"""
    return (o.get("message") or {}).get("content")


def text_blocks(content: object) -> list[str]:
    """把 content 轉成文字片段清單。"""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [str(b.get("text", "")) for b in content
            if isinstance(b, dict) and b.get("type") == "text"]


def is_injected(o: dict) -> bool:
    """移植 hooks\\claim-guard.ps1 Test-InjectedUserLine(L86–122)。"""
    if o.get("isMeta") is True:
        return True
    origin = o.get("origin")
    if isinstance(origin, dict) and origin.get("kind"):
        return origin["kind"] != "human"
    content = content_of(o)
    texts, all_text = [], True
    if isinstance(content, str):
        texts = [content]
    elif isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                texts.append(str(b.get("text", "")))
            else:
                all_text = False
    if not texts:
        return False
    if (texts[0].startswith("<task-notification>")
            or texts[0].startswith("Another Claude session sent a message")):
        return True
    return all_text and all(t.startswith("<system-reminder>") for t in texts)


def is_real_user(o: dict) -> bool:
    """與 claim-guard.ps1 L234–262 同一判準:非注入,且內容為字串,或有 text 區塊而沒有 tool_result。"""
    if o.get("type") != "user" or o.get("isSidechain") is True or is_injected(o):
        return False
    content = content_of(o)
    if isinstance(content, str):
        return True
    if not isinstance(content, list):
        return False
    types = {b.get("type") for b in content if isinstance(b, dict)}
    return "text" in types and "tool_result" not in types


def tool_uses(o: dict) -> list[dict]:
    """取出訊息中的 tool_use 區塊。"""
    c = content_of(o)
    if not isinstance(c, list):
        return []
    return [b for b in c if isinstance(b, dict) and b.get("type") == "tool_use"]


def tool_results(o: dict) -> list[dict]:
    """取出訊息中的 tool_result 區塊。"""
    c = content_of(o)
    if not isinstance(c, list):
        return []
    return [b for b in c if isinstance(b, dict) and b.get("type") == "tool_result"]


def result_text(block: dict) -> str:
    """取出 tool_result 區塊的文字。"""
    c = block.get("content")
    if isinstance(c, str):
        return c
    return "\n".join(text_blocks(c))


def excerpt(s: object, n: int = 120) -> str:
    """壓縮空白並截斷成摘錄。"""
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s[:n]


def tail_hit(text: object, regex: str, exempt_regex: str, tail_lines: int = 3) -> bool:
    """M3 判定:最後 tail_lines 個非空行命中 regex,且全文無豁免標記。"""
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    tail = "\n".join(lines[-tail_lines:])
    return bool(re.search(regex, tail)) and not re.search(exempt_regex, str(text))


def strings(o: object) -> Iterator[str]:
    """遞迴走訪巢狀結構,逐一產出其中的字串。"""
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v)


def fable_allowed(name: str | None, inp: dict) -> bool:
    """§3.5 規則 2 允許 Fable 自己寫的定稿文件(只看路徑與副檔名)。Bash/PowerShell 一律不允許。"""
    if name not in EDIT_TOOLS:
        return False
    p = str(inp.get("file_path") or "").replace("/", "\\").lower()
    if not p.endswith(".md") or "\\agents\\" in p:
        return False
    if "\\harness\\" in p:
        return p.endswith("\\harness\\41-lessons.md")
    return any(k in p for k in (
        "\\docs\\designs\\", "\\scratchpad\\", "side-session-notes", "\\memory\\"))


def hook_script(err_text: object) -> str:
    """從 hook 錯誤訊息抽出腳本檔名;抽不到回 ?。"""
    m = re.match(r"\s*\[([^\]]*)\]:", str(err_text))
    if not m:
        return "?"
    s = SCRIPT_RE.search(m.group(1))
    return s.group(0) if s else "?"


class Turn:
    def __init__(self, path, line, start):
        self.path, self.line, self.start = path, line, start
        self.rows = []  # (line, obj)


def split_turns(path: str) -> list[Turn]:
    """把 transcript 切成以真實使用者訊息為起點的回合。"""
    turns, cur = [], None
    for no, o in iter_lines(path):
        if is_real_user(o):
            start = parse_ts(o.get("timestamp"))
            cur = Turn(path, no, start) if start else None
            if cur:
                turns.append(cur)
                cur.rows.append((no, o))
            continue
        if cur is not None:
            cur.rows.append((no, o))
    return turns


def _load_schedule_prefix(path: str) -> str:
    """讀每日排程 prompt 的第 1 行當排程 session 的辨識前綴。

    Args:
        path: 排程 prompt 檔路徑。

    Returns:
        第 1 行(去頭尾空白);讀不到或檔案為空時回空字串(視為沒有排程前綴)。
    """
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return fh.readline().strip()
    except OSError:
        return ""


SCHEDULE_PREFIX = _load_schedule_prefix(SCHEDULE_PROMPT)


def is_scheduled_session(path: str) -> bool:
    """判斷 transcript 是不是每日排程 session(第一個 real user 訊息以排程 prompt 第 1 行開頭)。

    Args:
        path: transcript jsonl 路徑。

    Returns:
        是排程 session 為 True;沒有排程前綴或沒有 real user 訊息時為 False。
    """
    if not SCHEDULE_PREFIX:
        return False
    for _, o in iter_lines(path):
        if is_real_user(o):
            return any(t.lstrip().startswith(SCHEDULE_PREFIX) for t in text_blocks(content_of(o)))
    return False


def new_week() -> dict:
    """建立一週的空統計。"""
    return {"turns": 0, "M1": {"num": 0, "den": 0}, "M2": {"num": 0, "den": 0},
            "M3": {"num": 0, "den": 0},
            "M4": {"num": 0, "den": 0}, "M5": {"PASS": 0, "FAIL": 0, "none": 0},
            "M6": {}, "_m7": [],
            "M8": {"num": 0, "den": 0}, "M9": {"num": 0, "den": 0}}


def recall_text(utexts: list[str]) -> str:
    """M8 用的使用者文字:剝掉貼上區塊與 system-reminder,只留自己打的字。

    Args:
        utexts: 同一回合裡使用者訊息的文字片段。

    Returns:
        合併並剝除貼上區塊與 system-reminder 之後的文字。
    """
    return AUTOMATED_RE.sub("", REMINDER_RE.sub("", PASTED_RE.sub("", "\n".join(utexts))))


def vault_search(name: str | None, inp: object) -> bool:
    """這個 tool_use 算不算搜 vault(M8 分子排除條件之一)。

    Args:
        name: tool_use 的工具名稱。
        inp: tool_use 的 input 內容(任意 JSON 結構)。

    Returns:
        是 qmd 工具,或是 Read/Grep/Glob 類工具且參數指向 vault 或記憶資料夾時為 True。
    """
    if str(name).startswith("mcp__qmd__"):
        return True
    return name in VAULT_TOOLS and any(VAULT_RE.search(s) for s in strings(inp))


def scan_file(path: str, since: dt.date, until: dt.date, weeks: dict, samples: dict,
              seen_turns: set[str]) -> None:
    """掃描單一 transcript,把各指標累加進 weeks 與 samples。

    seen_turns 是跨檔共用的訊息 uuid:resume 或 fork 會把舊訊息複製到新檔,M4 只算第一次。
    """
    seen_ids = set()
    verifier = {}   # tool_use_id -> {"week","verdict","ts","line"}
    agent_ids = {}  # agentId -> tool_use_id
    # 一個 jsonl = 一個 session
    m9 = {"week": None, "dispatch": 0, "progress": False, "line": None, "ts": None}
    # 排程 session 不計入 M4(附錄 C 會把糾正原文接進排程 prompt)
    scheduled = is_scheduled_session(path)
    for t in split_turns(path):
        d = t.start.date()
        in_range = since <= d <= until
        wk = iso_week(d)
        w = weeks.setdefault(wk, new_week()) if in_range else None

        def add_sample(m: str, line: int, text: object, ts: dt.datetime = t.start) -> None:
            """登記一筆樣本(只收範圍內的回合)。"""
            if in_range:
                samples[m].append(
                    (ts.isoformat(), {"path": path, "line": line, "excerpt": excerpt(text)}))

        has_fable = fable_self = False
        fable_line = None
        code_edit_idx = check_idx = -1
        last_edit_line = last_edit_path = None
        final_text, final_line = None, None
        tokens = 0
        recalled = False
        if in_range and m9["week"] is None:
            m9.update(week=wk, line=t.line, ts=t.start.isoformat())
        for i, (no, o) in enumerate(t.rows):
            typ = o.get("type")
            side = o.get("isSidechain") is True
            if typ == "assistant" and not side:
                msg = o.get("message") or {}
                model = str(msg.get("model", ""))
                mid = msg.get("id")
                if mid and mid not in seen_ids:
                    seen_ids.add(mid)
                    u = msg.get("usage") or {}
                    tokens += sum(int(u.get(k) or 0) for k in USAGE_KEYS)
                is_fable = "fable" in model
                has_fable = has_fable or is_fable
                for tu in tool_uses(o):
                    name, inp = tu.get("name"), tu.get("input") or {}
                    recalled = recalled or vault_search(name, inp)
                    if in_range and name in AGENT_TOOLS:
                        m9["dispatch"] += 1
                    if name in EDIT_TOOLS and PROGRESS_RE.search(str(inp.get("file_path") or "")):
                        m9["progress"] = True
                    if (is_fable and name in SELF_TOOLS and not fable_self
                            and not fable_allowed(name, inp)):
                        fable_self, fable_line = True, (
                            no, f"{name} {inp.get('command') or inp.get('file_path') or ''}")
                    if name in EDIT_TOOLS:
                        fp = str(inp.get("file_path") or inp.get("notebook_path") or "")
                        if (os.path.splitext(fp)[1].lower() in CODE_EXT
                                and not SCRATCH_RE.search(fp)):
                            code_edit_idx, last_edit_line, last_edit_path = i, no, fp
                    if name in SHELL_TOOLS:
                        cmd = str(inp.get("command") or "")
                        if TEST_RE.search(cmd) or EXEC_RE.search(cmd):
                            check_idx = i
                    if name in AGENT_TOOLS:
                        st = inp.get("subagent_type")
                        if st in CHECK_AGENTS:
                            check_idx = i
                        if st == "verifier" and tu.get("id") and in_range:
                            verifier[tu["id"]] = {
                                "week": wk, "verdict": None, "ts": t.start.isoformat(), "line": no}
                texts = [x for x in text_blocks(msg.get("content")) if x.strip()]
                if texts:
                    final_text, final_line = "\n".join(texts), no
            if typ == "user":
                for tr in tool_results(o):
                    v = verifier.get(tr.get("tool_use_id"))
                    if v is None:
                        continue
                    txt = result_text(tr)
                    m = AGENT_ID_RE.search(txt)
                    if m:
                        agent_ids[m.group(1)] = tr.get("tool_use_id")
                    vm = VERDICT_RE.search(txt)
                    if vm and v["verdict"] is None:
                        v["verdict"] = vm.group(1)
            if typ != "assistant" and agent_ids:
                # 背景子代理的回報可能落在 user、queue-operation 或 attachment(queued_command)行
                for txt in strings(o):
                    if "VERDICT" not in txt:
                        continue
                    for m in HANDBACK_ID_RE.finditer(txt):
                        tid = agent_ids.get(m.group(1) or m.group(2))
                        if tid and verifier[tid]["verdict"] is None:
                            vm = VERDICT_RE.search(txt)
                            if vm:
                                verifier[tid]["verdict"] = vm.group(1)
            if typ == "attachment" and not recalled:
                # recall_hook 的注入落在 hook_success / hook_additional_context;
                # 其他 attachment(檔案內容等)可能剛好含標記,不算
                att = o.get("attachment") or {}
                if att.get("type") in HOOK_OUTPUT_TYPES:
                    recalled = any(RECALL_MARK in s for s in strings(att))
            if typ == "attachment" and in_range:
                att = o.get("attachment") or {}
                if att.get("type") == "hook_blocking_error":
                    be = att.get("blockingError")
                    err = be.get("blockingError", "") if isinstance(be, dict) else be
                    key = f"{att.get('hookName', '?')}|{hook_script(err)}"
                    w["M6"][key] = w["M6"].get(key, 0) + 1
                    add_sample("M6", no, f"{key} {err}")
        if not in_range:
            continue
        w["turns"] += 1
        if has_fable:
            w["M1"]["den"] += 1
            if fable_self:
                w["M1"]["num"] += 1
                add_sample("M1", fable_line[0], fable_line[1])
        if code_edit_idx >= 0:
            w["M2"]["den"] += 1
            if check_idx < code_edit_idx:
                w["M2"]["num"] += 1
                add_sample("M2", last_edit_line, last_edit_path)
        if final_text is not None:
            w["M3"]["den"] += 1
            if tail_hit(final_text, M3_RE, M3_EXEMPT_RE):
                w["M3"]["num"] += 1
                lines = [x for x in final_text.splitlines() if x.strip()]
                add_sample("M3", final_line, " / ".join(lines[-3:]))
        first = t.rows[0][1]
        utexts = [x for x in text_blocks(content_of(first)) if not x.startswith("<system-reminder")]
        # compaction 摘要行對 claim-guard 仍是回合起點,但不是使用者打的字:不進 M4 分子分母
        compact = (bool(first.get("isCompactSummary"))
                   or any(x.startswith(COMPACT_PREFIX) for x in utexts))
        if not compact and not scheduled:
            rtext = recall_text(utexts)
            # M4 只算使用者親手打的字(2026-12-29 起):排除貼上內容、程式送出的訊息、複製的舊訊息
            uid = first.get("uuid")
            if first.get("turnOrigin") in (None, "human") and uid not in seen_turns:
                w["M4"]["den"] += 1
                if uid:
                    seen_turns.add(uid)
                if M4_RE.search(rtext):
                    w["M4"]["num"] += 1
                    add_sample("M4", t.line, rtext.strip())
            if re.search(RECALL_RE, rtext):
                w["M8"]["den"] += 1
                if not recalled:
                    w["M8"]["num"] += 1
                    add_sample("M8", t.line, rtext)
        if tokens > 0:
            w["_m7"].append(tokens)
    if m9["week"] is not None and m9["dispatch"] >= M9_MIN_DISPATCH:
        weeks[m9["week"]]["M9"]["den"] += 1
        if not m9["progress"]:
            weeks[m9["week"]]["M9"]["num"] += 1
            samples["M9"].append((m9["ts"], {"path": path, "line": m9["line"],
                                             "excerpt": f"主線派工 {m9['dispatch']} 次,沒寫進度檔"}))
    for v in verifier.values():
        weeks[v["week"]]["M5"][v["verdict"] or "none"] += 1
        samples["M5"].append(
            (v["ts"], {"path": path, "line": v["line"], "excerpt": v["verdict"] or "none"}))


def build(since: dt.date, until: dt.date, projects: str) -> dict:
    """掃描所有 transcript 並彙整成逐週結果。"""
    weeks, samples = {}, {m: [] for m in METRICS}
    cut = dt.datetime.combine(since, dt.time()).timestamp() - 86400
    files = sorted(f for f in glob.glob(projects) if os.path.getmtime(f) >= cut)
    seen_turns: set[str] = set()
    for f in files:
        scan_file(f, since, until, weeks, samples, seen_turns)
    out_weeks = []
    for wk in sorted(weeks):
        w = weeks[wk]
        m7 = w.pop("_m7")
        w["M7_median"] = int(statistics.median(m7)) if m7 else None
        out_weeks.append({"week": wk, **w})
    out_samples = {m: [s for _, s in sorted(v, key=lambda x: x[0])[-5:]]
                   for m, v in samples.items() if m != "M7"}
    return {"generated": dt.datetime.now().isoformat(timespec="seconds"),
            "since": since.isoformat(),
            "until": until.isoformat(), "projects": projects, "files": len(files),
            "weeks": out_weeks, "samples": out_samples}


def pct(r: dict) -> str:
    """把 num/den 格式化成「分子/分母 (百分比)」。"""
    return f"{r['num']}/{r['den']}" + (f" ({100 * r['num'] / r['den']:.1f}%)" if r["den"] else "")


def render_md(data: dict) -> str:
    """把彙整結果轉成 Markdown 報告。"""
    out = [f"# loop 遙測 {data['generated'][:10]}", "",
           f"範圍 {data['since']} ~ {data['until']}・檔案 {data['files']}"
           "・設計:docs\\designs\\2026-12-01-loop-eval.md", "",
           "M1 Fable 主對話自己動手・M2 改程式碼後未檢查・M3 收尾問句・M4 使用者糾正"
           "・M5 verifier 判定・M6 hook 擋下・M7 每回合 token 中位數"
           "・M8 回想型提問沒回想・M9 長編排(主線派工≥20)沒進度檔", "",
           "| 週 | 回合 | M1 | M2 | M3 | M4 | M5 P/F/無 | M6 | M7 | M8 | M9 |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for w in data["weeks"]:
        m5 = w["M5"]
        out.append(f"| {w['week']} | {w['turns']} | {pct(w['M1'])} | {pct(w['M2'])} "
                   f"| {pct(w['M3'])} | {pct(w['M4'])} | "
                   f"{m5['PASS']}/{m5['FAIL']}/{m5['none']} | {sum(w['M6'].values())} | "
                   f"{w['M7_median'] if w['M7_median'] is not None else '-'} "
                   f"| {pct(w['M8'])} | {pct(w['M9'])} |")
    m6 = {}
    for w in data["weeks"]:
        for k, n in w["M6"].items():
            m6[k] = m6.get(k, 0) + n
    out += ["", "## M6 明細(hookName|腳本)", ""]
    out += [f"- {k}:{n}" for k, n in sorted(m6.items(), key=lambda x: -x[1])] or ["- 無"]
    out += ["", "## 樣本(各指標最後 5 筆)", ""]
    for m, ss in data["samples"].items():
        out.append(f"### {m}")
        out += [f"- `{s['path']}:{s['line']}` {s['excerpt']}" for s in ss] or ["- 無"]
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    """命令列入口。"""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True, type=dt.date.fromisoformat)
    ap.add_argument("--until", type=dt.date.fromisoformat, default=dt.date.today())
    ap.add_argument("--projects", default=DEFAULT_PROJECTS)
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    data = build(a.since, a.until, a.projects)
    os.makedirs(a.out, exist_ok=True)
    stem = os.path.join(a.out, f"loop-telemetry-{dt.date.today().isoformat()}")
    with open(stem + ".json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(stem + ".md", "w", encoding="utf-8", newline="\n") as f:
        f.write(render_md(data) + "\n")
    print(f"weeks={len(data['weeks'])} files={data['files']} -> {stem}.md/.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
