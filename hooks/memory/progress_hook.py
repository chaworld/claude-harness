"""進度檔 hook:長編排到門檻提醒建進度檔,壓縮或續接後把進度檔注入回 context。

設計:C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-01-memory-loop.md(P2-1)。
進度檔:C:\\Users\\USER\\.claude\\progress\\<cwd slug>-<hash8>-<session 前 8 碼>.md,
四段 `## 目標`、`## 已完成`、`## 下一步`、`## 阻塞`。每個 session 一份:只注入這個 session 自己寫過的那份,
其他的只列檔名與目標(同一資料夾共用一份時,39 次注入有 17 次送到不相干的工作)。
記憶索引補送(L360):session 的自動記憶目錄(transcript 同層的 memory)不是 vault 時,
SessionStart 一併注入 vault 的 MEMORY.md;專案自己的記憶照常由 Claude Code 載入。

用法(settings.json):
    progress_hook.py --event session-start   # SessionStart startup|resume|clear|compact
    progress_hook.py --event post-tool       # PostToolUse Agent|Task|Write|Edit
一律 fail-open:任何錯誤都 exit 0、不輸出。
快速路徑:post-tool 只管派工與寫進 progress 資料夾的檔,原始位元組兩者都沒有就直接結束。
"""
from __future__ import annotations

import os
import sys

_RAW: bytes | None = None
if __name__ == "__main__" and "post-tool" in sys.argv:
    _RAW = sys.stdin.buffer.read()
    _DIR = os.path.basename(os.environ.get("MEMORY_HOOK_PROGRESS_DIR") or "progress")
    if (_DIR.lower().encode("utf-8") not in _RAW.lower() and b'"Agent"' not in _RAW
            and b'"Task"' not in _RAW and b"\\u" not in _RAW):
        sys.exit(0)

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memory_common as mc  # noqa: E402

LOG = mc.get_logger("progress_hook")
SECTIONS = ("## 目標", "## 已完成", "## 下一步", "## 阻塞")
INJECT_MAX_CHARS = 8000
RECENT_DAYS = 14
MAX_LISTED = 5
STATE_TTL_DAYS = 7
NUDGE_FIRST = 20
NUDGE_EVERY = 10
DAY_SEC = 86400
MEMORY_INDEX_MARK = "〔記憶索引〕"
INDEX_INJECT_MAX_CHARS = 12000


def template(cwd: str) -> str:
    """進度檔模板。"""
    body = "\n".join(f"{s}\n- (待填)" for s in SECTIONS)
    return f"# 進度:{cwd}\n{body}\n"


def state_path(session_id: str) -> str:
    """session 計數狀態檔路徑(session_id 只留安全字元)。"""
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id) or "unknown"
    return os.path.join(mc.PROGRESS_DIR, ".state", f"{safe}.json")


def load_state(path: str) -> dict[str, int]:
    """讀狀態檔;不存在或壞掉就從 0 開始。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"dispatch": 0, "nudged_at": 0}
    return {"dispatch": int(data.get("dispatch", 0)), "nudged_at": int(data.get("nudged_at", 0))}


def save_state(path: str, state: dict[str, int]) -> None:
    """原子寫入狀態檔。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def cleanup_states(now: float) -> None:
    """刪掉超過 STATE_TTL_DAYS 沒動的狀態檔。"""
    d = os.path.join(mc.PROGRESS_DIR, ".state")
    if not os.path.isdir(d):
        return
    for name in os.listdir(d):
        p = os.path.join(d, name)
        try:
            if now - os.path.getmtime(p) > STATE_TTL_DAYS * DAY_SEC:
                os.remove(p)
        except OSError as e:
            LOG.warning("清狀態檔失敗 %s: %s", p, e)


def vault_linked(transcript_path: str) -> bool:
    """這個 session 的自動記憶目錄是不是 vault(junction 或同一實體路徑)。

    不知道 transcript 位置就當作已連上(寧可不送,也不重複送)。
    """
    if not transcript_path:
        return True
    mem = os.path.join(os.path.dirname(transcript_path), "memory")
    if not os.path.isdir(mem):
        return False
    real = os.path.normcase(os.path.realpath(mem))
    return real == os.path.normcase(os.path.realpath(mc.MEMORY_DIR))


def vault_index_context() -> str:
    """vault MEMORY.md 的注入文字;讀不到就回空字串。"""
    index = os.path.join(mc.MEMORY_DIR, mc.INDEX_NAME)
    text = (mc.read_note(index) or "").strip()
    if not text:
        return ""
    if len(text) > INDEX_INJECT_MAX_CHARS:
        text = text[:INDEX_INJECT_MAX_CHARS] + "\n…(超過上限已截斷,全文見檔案)"
    return (f"{MEMORY_INDEX_MARK}這個工作資料夾的自動記憶沒有接到 vault,下面是使用者在 vault 的長期記憶索引"
            f"({index})。條目連結的檔案都在 {mc.MEMORY_DIR};跟手上工作有關的偏好與糾正,"
            f"交付前先 Read 原文並遵守。\n{text}")


def recent_list(cwd: str, own_path: str) -> str:
    """這個工作目錄近期的進度檔清單(檔名、幾天前、目標一行);沒有就回空字串。"""
    now = time.time()
    rows: list[str] = []
    for path in mc.progress_files(cwd):
        if len(rows) == MAX_LISTED:
            break
        try:
            age_days = int((now - os.path.getmtime(path)) // DAY_SEC)
        except OSError:
            continue
        if age_days <= RECENT_DAYS:
            rows.append(f"- {path}({age_days} 天前更新):{mc.progress_goal(path)}")
    if not rows:
        return ""
    own = f"這次的工作要記進度就寫到 {own_path},不要寫進別件工作的檔。" if own_path else ""
    return (f"{mc.PROGRESS_MARK}這個工作目錄有其他工作的進度檔。只有要接續其中一件時才讀那一份,不相干就忽略。"
            + own + "\n" + "\n".join(rows))


def on_session_start(data: dict) -> None:
    """compact/resume 注入這個 session 自己寫過的進度檔全文;其他情況只列近期進度檔。

    自動記憶目錄不是 vault 時,同一次輸出再附上 vault 的記憶索引。
    """
    source = str(data.get("source") or "")
    cwd = str(data.get("cwd") or "")
    transcript = str(data.get("transcript_path") or "")
    cleanup_states(time.time())
    parts: list[str] = []
    path = mc.owned_progress(transcript) if source in ("compact", "resume") else None
    if path:
        text = mc.read_progress(path)
        if len(text) > INJECT_MAX_CHARS:
            text = text[:INJECT_MAX_CHARS] + "\n…(超過上限已截斷,全文見檔案)"
        parts.append(f"{mc.PROGRESS_MARK}{path}\n{text}\n接續工作前先對照這份進度;進度有變就更新這個檔。")
        LOG.info("注入進度檔(%s)%s", source, path)
    else:
        session_id = str(data.get("session_id") or "")
        listing = recent_list(cwd, mc.progress_path(cwd, session_id) if session_id else "")
        if listing:
            parts.append(listing)
            LOG.info("列出進度檔(%s)%s", source, cwd)
    if not vault_linked(transcript):
        index = vault_index_context()
        if index:
            parts.append(index)
            LOG.info("補送 vault 記憶索引(%s)%s", source, os.path.dirname(transcript))
    if parts:
        mc.emit_context("SessionStart", "\n\n".join(parts))


def on_agent(data: dict) -> None:
    """主線派工計數;到門檻且這個 session 還沒有自己的進度檔就提醒建檔。"""
    if data.get("agent_id"):
        return  # 子代理裡的派工不算主線
    sp = state_path(str(data.get("session_id") or ""))
    state = load_state(sp)
    state["dispatch"] += 1
    n = state["dispatch"]
    path = mc.progress_path(str(data.get("cwd") or ""), str(data.get("session_id") or ""))
    due = n >= NUDGE_FIRST and (n - NUDGE_FIRST) % NUDGE_EVERY == 0
    if (due and not os.path.isfile(path)
            and not mc.owned_progress(str(data.get("transcript_path") or ""))):
        state["nudged_at"] = n
        mc.emit_context("PostToolUse", f"{mc.PROGRESS_MARK}本 session 主線已派工 {n} 次,還沒有進度檔。"
                        f"現在用 Write 建立 {path},內容照下面四段填實際狀況(壓縮後會自動注入回來):\n"
                        + template(str(data.get("cwd") or "")))
        LOG.info("提醒建進度檔 n=%d %s", n, path)
    save_state(sp, state)


def on_write(data: dict) -> None:
    """寫到進度檔時檢查四段標題。"""
    target = os.path.normpath(str((data.get("tool_input") or {}).get("file_path") or ""))
    parent = os.path.normcase(os.path.dirname(target))
    if (parent != os.path.normcase(os.path.normpath(mc.PROGRESS_DIR))
            or not target.lower().endswith(".md")):
        return
    text = mc.read_progress(target)
    heads = {ln.strip() for ln in text.splitlines()}
    missing = [s for s in SECTIONS if s not in heads]
    if missing:
        mc.emit_context("PostToolUse", f"{mc.PROGRESS_MARK}進度檔缺少段落:{'、'.join(missing)}。"
                        f"四段固定為 {'、'.join(SECTIONS)},請補上。")


def main(argv: list[str] | None = None) -> int:
    """hook 進入點。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", default="")
    a, _ = ap.parse_known_args(argv)  # 不用 parse_args:參數錯誤會 exit 2,對 PostToolUse 等於擋下工具
    if a.event not in ("session-start", "post-tool"):
        LOG.error("未知的 --event:%r", a.event)
        return 0
    data = mc.read_stdin_json(_RAW)
    if a.event == "session-start":
        on_session_start(data)
    elif data.get("tool_name") in ("Agent", "Task"):
        on_agent(data)
    elif data.get("tool_name") in ("Write", "Edit"):
        on_write(data)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 — hook 必須 fail-open
        mc.get_logger("progress_hook").exception("progress_hook 失敗")
        sys.exit(0)
