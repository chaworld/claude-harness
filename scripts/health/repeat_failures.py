"""列出跨對話重犯的指令錯誤,當作「該做成檢查」的名單(40-evolution §4「第 2 次就做成檢查」的計數器)。

用法: python -X utf8 repeat_failures.py [--days 30] [--top 15] [--projects-dir DIR]
只讀對話紀錄,不寫檔。資料來源是 transcript 本身,所以不需要另外掛 hook 記錄失敗。
"""
import argparse
import builtins
import collections
import glob
import json
import os
import re
import time
from collections.abc import Iterator

PROJECTS: str = r"C:\Users\USER\.claude\projects"

# 守衛擋下、權限拒絕不是指令本身的錯(守衛另有 rule_audit.py 統計)
SKIP: re.Pattern[str] = re.compile(
    r"hook (?:blocking )?error|BLOCKED|<tool_use_error>|doesn't want to proceed|was rejected|"
    r"Permission (?:for|to use)|has been denied|auto mode|requires approval", re.I)
# 測試斷言失敗是開發中的正常循環
TEST_FAIL: re.Pattern[str] = re.compile(
    r"AssertionError|^FAILED |^E  |\b\d+ failed\b|Tests? failed", re.M)
ERROR_LINE: re.Pattern[str] = re.compile(
    r"(?i)\b\w*(?:error|exception)\b|\bfatal\b|\bdenied\b|not found|no such|cannot|can't|unable to|"
    r"\bfailed\b|unexpected|unrecognized|not recognized|refused|timed out|找不到|無法|不存在|拒絕")
# 看起來像錯誤、其實沒有資訊的行:robocopy 表頭、單獨一個 exception:
NOISE: re.Pattern[str] = re.compile(r"^total copied skipped|^\w*(?:error|exception):?$")
# 報告裡的錯誤欄只印這些詞與內建例外的名稱,其他字一律換成 …。錯誤訊息可能帶著密碼,
# 而密碼的寫法列不完,所以列「可以印的」而不是「要遮的」。
SAFE_WORDS: frozenset[str] = frozenset(
    "a access after ambiguous any argument at attribute before bytes byte can can't cannot "
    "character codec column command connect could couldn't data decode decoder denied detected "
    "directories directory does doesn't encode end eof error escape exception exist expected "
    "expecting exit failed failure fatal file find for found from git has illegal in index "
    "indices input integer invalid is it json line list literal looking ls matching missing "
    "module multibyte must name named needed no non not object of open operation option or out "
    "parent path permission position range recognized refused reset revision sequence single "
    "specified str string subscriptable such syntax system terminated than the timed timeout to "
    "token truncated type unable unexpected unicode unicodeescape unknown unrecognized "
    "unterminated value variable was while with "
    "calledprocesserror jsondecodeerror timeoutexpired winerror errno "
    "無法存取 沒有此一檔案或目錄 系統找不到指定的檔案 系統找不到指定的路徑 找不到 無法將 "
    "字詞辨識為 存取被拒 拒絕存取".split()
) | {name.lower() for name in dir(builtins) if name.endswith(("Error", "Exception", "Expired"))}
IS_ERROR: re.Pattern[bytes] = re.compile(rb'"is_error":\s*true')
PATHLIKE: re.Pattern[str] = re.compile(
    r"(?:[A-Za-z]:|~|\.{1,2})?(?:[\\/]+[^\\/\s'\":]+)+[\\/]?")


def fingerprint(error: str) -> str:
    """把錯誤訊息去掉路徑與數字,變成可以跨對話比對的一行。

    只供分組用:內容可能含密碼,不能輸出,要輸出用 label。

    Args:
        error: 工具回傳的完整錯誤文字。

    Returns:
        指紋;不是指令本身的錯、或找不到代表性的錯誤行時回空字串。
    """
    if SKIP.search(error[:600]) or TEST_FAIL.search(error):
        return ""
    lines = [ln.strip() for ln in error.replace("\r", "\n").split("\n")]
    hits = [ln for ln in lines if ERROR_LINE.search(ln)]
    if not hits:
        return ""
    line = PATHLIKE.sub("<p>", hits[-1][:400])
    line = re.sub(r"0x[0-9a-fA-F]+|\b[0-9a-f]{7,40}\b|\d+", "#", line)
    line = re.sub(r"\s+", " ", line).strip().lower()[:200]
    return "" if NOISE.search(line) else line


def label(mark: str) -> str:
    """指紋可以印出來的部分:只留 SAFE_WORDS 裡的詞,連續被拿掉的字合成一個 …。"""
    words = [w if w in SAFE_WORDS else "…" for w in re.findall(r"[^\W_][\w']*|<p>", mark)]
    return " ".join(w for w, before in zip(words, ["", *words]) if (w, before) != ("…", "…"))


def _line_at(data: bytes, pos: int) -> dict:
    """取出 pos 所在的那一行並解析成 dict;壞行回空 dict。"""
    end = data.find(b"\n", pos)
    try:
        row = json.loads(data[data.rfind(b"\n", 0, pos) + 1:end if end >= 0 else len(data)])
    except ValueError:
        return {}
    return row if isinstance(row, dict) else {}


def _items(row: dict) -> list[dict]:
    """一筆紀錄的 content 區塊(只留 dict)。"""
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [i for i in content if isinstance(i, dict)] if isinstance(content, list) else []


def _find_call(data: bytes, uid: str, before: int) -> dict:
    """從 before 往回找 id 為 uid 的工具呼叫;呼叫就在結果前面不遠,往回找比從頭找快。"""
    pos = data.rfind(uid.encode(), 0, max(before, 0))
    while pos >= 0:
        for item in _items(_line_at(data, pos)):
            if item.get("id") == uid:
                return item
        pos = data.rfind(uid.encode(), 0, max(data.rfind(b"\n", 0, pos), 0))
    return {}


def shell_failures(path: str) -> Iterator[tuple[str, str, str, str]]:
    """從一個 transcript 取出失敗的 Bash/PowerShell 呼叫。

    先在位元組層級找出錯誤行,只解析那幾行與對應的呼叫(對話紀錄合計數 GB,逐行解析太慢)。

    Yields:
        (時間, 對話 ID, 指令, 錯誤文字)。
    """
    with open(path, "rb") as handle:
        data = handle.read()
    done = -1
    for hit in IS_ERROR.finditer(data):
        if hit.start() < done:
            continue  # 同一行有多個錯誤,上一輪已經處理完
        done = data.find(b"\n", hit.end()) if data.find(b"\n", hit.end()) >= 0 else len(data)
        row = _line_at(data, hit.start())
        for item in _items(row):
            uid = str(item.get("tool_use_id") or "")
            if not item.get("is_error") or not uid:
                continue
            use = _find_call(data, uid, data.rfind(b"\n", 0, hit.start()))
            if use.get("name") not in ("Bash", "PowerShell"):
                continue
            body = item.get("content")
            if isinstance(body, list):
                body = "\n".join(str(b.get("text", "")) for b in body if isinstance(b, dict))
            yield (str(row.get("timestamp") or ""), str(row.get("sessionId") or ""),
                   str((use.get("input") or {}).get("command", "")), str(body or ""))


def repeats(projects_dir: str, days: int, min_sessions: int = 2) -> list[dict]:
    """統計近 days 天在 min_sessions 個以上對話出現過的錯誤。

    Returns:
        [{error, sessions, count, last, session}],依對話數、次數由多到少;session 是最近一次的對話 ID。
        error 是 label 的結果。不回傳指令與錯誤原文,因為結果會寫進健檢報告。
    """
    cut = time.time() - days * 86400
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(cut))
    groups: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    seen: set[tuple[str, str]] = set()  # 接續或分岔的對話會把舊訊息再存一份
    for path in glob.glob(os.path.join(projects_dir, "**", "*.jsonl"), recursive=True):
        if os.path.getmtime(path) < cut:
            continue
        for stamp, session, command, error in shell_failures(path):
            if stamp < since or (stamp, command) in seen:
                continue
            seen.add((stamp, command))
            mark = fingerprint(error)
            if mark:
                groups[mark].append((stamp, session))
    out = []
    for mark, rows in groups.items():
        sessions = {session for _, session in rows}
        if len(sessions) >= min_sessions:
            stamp, session = max(rows)
            out.append({"error": label(mark), "sessions": len(sessions), "count": len(rows),
                        "last": stamp[:10], "session": session})
    return sorted(out, key=lambda r: (-r["sessions"], -r["count"], r["error"]))


def table(rows: list[dict], top: int) -> list[str]:
    """把統計結果排成 Markdown 表格的各行。"""
    def cell(text: str) -> str:
        """去掉會弄壞表格的字元。"""
        return re.sub(r"\s+", " ", text).replace("|", "\\|").replace("`", "'")
    out = ["| 對話數 | 次數 | 最近 | 錯誤 | 最近一次的對話 |", "|---|---|---|---|---|"]
    out += [f"| {r['sessions']} | {r['count']} | {r['last']} | {cell(r['error'][:110])} "
            f"| {cell(r['session'])} |" for r in rows[:top]]
    return out


def main() -> None:
    """命令列進入點。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--projects-dir", default=PROJECTS)
    a = ap.parse_args()
    rows = repeats(a.projects_dir, a.days)
    print(f"近 {a.days} 天有 {len(rows)} 種錯誤在 2 個以上的對話出現過:")
    print("\n".join(table(rows, a.top)))


if __name__ == "__main__":
    main()
