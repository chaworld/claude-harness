"""UserPromptSubmit hook:回想型提問自動先搜 vault,把前幾筆結果注入 context。

設計:C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-01-memory-loop.md(P2-4)。
命中 RECALL_RE → 剝掉虛詞抽關鍵詞 → `qmd search`(BM25)→ 取前 3 筆輸出 `〔記憶回想〕`。
沒命中、搜不到、qmd 失敗或逾時 → 不輸出、exit 0(fail-open)。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memory_common as mc  # noqa: E402

LOG = mc.get_logger("recall_hook")
QMD_DEFAULT = r"C:\Users\USER\AppData\Roaming\npm\qmd.cmd"
COLLECTION = "onedream"
TOP_N = 3
SEARCH_N = 5
BUDGET_SEC = 4.5          # settings.json timeout 10 秒,留一半餘裕
MAX_QUERIES = 4
MAX_TOKENS = 4
# 回想句型裡的虛詞,先剝掉再抽關鍵詞(長的先剝)
STOP_PHRASES = sorted({
    "之前", "上次", "以前", "先前", "是不是", "有沒有", "寫過", "記過", "說過", "決定過", "做過", "存過", "提過",
    "參考", "按照", "沿用", "那種", "那個", "格式", "方式", "做法", "寫法", "模板", "樣式", "條列式", "條列",
    "給我", "幫我", "怎麼", "如何", "甚麼", "什麼", "做了", "做啥", "一下", "看法", "想法", "立場", "繼續",
    "我們", "我的", "你的", "的", "我", "你", "了", "嗎", "吧", "呢", "啥", "用", "照", "是", "跟", "和",
}, key=len, reverse=True)
CORRECTION_HINT = (
    f"{mc.CORRECTION_MARK}這則訊息像在糾正或指出更好的做法。照 CLAUDE.md 第 6 條:本回合除了修好眼前這次,"
    "還要把做法寫成通則,存進 skill、41-lessons 或 feedback 記憶;存成記憶時加頂層欄位 trial_until(建立日+14 天)"
    "與 recur_re(單引號包住、比對同類糾正的 regex),並在回覆講存在哪。"
)
TOKEN_RE =re.compile(r"[A-Za-z][A-Za-z0-9_.+-]+|[\u4e00-\u9fff]{2,}")


def keywords(text: str) -> list[str]:
    """從回想提問抽關鍵詞:剝虛詞後取英數詞與連續中文;長度由長到短,最多 MAX_TOKENS 個。

    Args:
        text: 清理過的使用者訊息。

    Returns:
        關鍵詞清單(可能是空的)。
    """
    for phrase in STOP_PHRASES:
        text = text.replace(phrase, " ")
    seen: list[str] = []
    for tok in TOKEN_RE.findall(text):
        if tok.lower() not in (s.lower() for s in seen):
            seen.append(tok)
    return sorted(seen, key=len, reverse=True)[:MAX_TOKENS]


def query_plan(tokens: list[str]) -> list[str]:
    """依序要試的查詢:全部關鍵詞 → 各關鍵詞單獨 → 長中文詞切兩字一組。"""
    plan = [" ".join(tokens)] if len(tokens) > 1 else []
    plan += tokens
    for tok in tokens:
        if re.fullmatch(r"[\u4e00-\u9fff]{4,}", tok):
            plan += [tok[i:i + 2] for i in range(0, len(tok) - 1, 2)]
    out: list[str] = []
    for q in plan:
        if q not in out:
            out.append(q)
    return out[:MAX_QUERIES]


def qmd_command() -> list[str]:
    """qmd 執行檔;測試可用 MEMORY_HOOK_QMD 換成假腳本(.py 以目前的 python 執行)。"""
    exe = os.environ.get("MEMORY_HOOK_QMD") or (
        QMD_DEFAULT if os.path.exists(QMD_DEFAULT) else shutil.which("qmd")
    )
    if not exe:
        return []
    return [sys.executable, exe] if exe.lower().endswith(".py") else [exe]


def run_qmd(cmd: list[str], query: str, timeout: float) -> list[dict]:
    """跑一次 qmd search;逾時整棵行程樹砍掉。

    Args:
        cmd: qmd_command() 的結果。
        query: 查詢字串。
        timeout: 秒。

    Returns:
        qmd 的 JSON 結果清單;失敗回空清單。
    """
    args = cmd + ["search", query, "-c", COLLECTION, "-n", str(SEARCH_N), "--json"]
    proc = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False
        )
        proc.kill()
        LOG.warning("qmd 逾時:%s", query)
        return []
    try:
        data = json.loads(out.decode("utf-8", errors="replace") or "[]")
    except ValueError:
        LOG.warning("qmd 輸出不是 JSON:%r", out[:200])
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def search(tokens: list[str]) -> list[dict]:
    """照 query_plan 依序查,湊滿 TOP_N 筆或用完時間預算為止;同一檔取最高分。"""
    cmd = qmd_command()
    if not cmd:
        LOG.warning("找不到 qmd")
        return []
    deadline = time.monotonic() + BUDGET_SEC
    best: dict[str, dict] = {}
    for q in query_plan(tokens):
        left = deadline - time.monotonic()
        if left <= 0.2:
            break
        for item in run_qmd(cmd, q, left):
            key = str(item.get("file") or item.get("docid"))
            if key not in best or (
                float(item.get("score") or 0) > float(best[key].get("score") or 0)
            ):
                best[key] = item
        if len(best) >= TOP_N:
            break
    return sorted(best.values(), key=lambda d: -float(d.get("score") or 0))[:TOP_N]


def render(items: list[dict]) -> str:
    """把搜尋結果排成注入文字。"""
    lines = [f"{mc.RECALL_MARK}這則訊息像在問以前的紀錄,vault 關鍵詞搜尋的前 {len(items)} 筆:"]
    for d in items:
        title = str(d.get("title") or os.path.basename(str(d.get("file") or "")))
        docid = str(d.get("docid") or "").lstrip("#")
        lines.append(f"- {title}({d.get('file')} #{docid},分數 {float(d.get('score') or 0):.2f})")
    lines.append("相關就用 mcp__qmd__get 讀全文再回答;不相關就忽略,必要時自己再搜。")
    return "\n".join(lines)


def main() -> int:
    """hook 進入點。"""
    data = mc.read_stdin_json()
    prompt = mc.clean_prompt(str(data.get("prompt") or ""))
    hint = ""
    if re.search(mc.CORRECTION_RE, prompt):
        hint = CORRECTION_HINT
        LOG.info("命中糾正:%s", prompt[:80])
    items: list[dict] = []
    tokens: list[str] = []
    if re.search(mc.RECALL_RE, prompt):
        tokens = keywords(prompt)
        if not tokens:
            LOG.info("命中回想但抽不到關鍵詞:%s", prompt[:80])
        else:
            items = search(tokens)
            if not items:
                LOG.info("命中回想但沒有結果:%s", tokens)
    if not hint and not items:
        return 0
    text = "\n\n".join(part for part in (hint, render(items) if items else "") if part)
    mc.emit_context("UserPromptSubmit", text)
    if items:
        LOG.info("注入 %d 筆:%s", len(items), tokens)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 — hook 必須 fail-open,任何例外都不能擋住使用者訊息
        mc.get_logger("recall_hook").exception("recall_hook 失敗")
        sys.exit(0)
