"""PostToolUse hook:讀到記憶筆時,被取代就指向新筆,過期就提醒引用前先查證。

設計:C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-01-memory-loop.md(P2-3)。
掛在 PostToolUse matcher `Read|mcp__qmd__get|mcp__qmd__multi_get`。一律 fail-open:任何錯誤都 exit 0、不輸出。
快速路徑:記憶筆路徑必含 memory 字樣,原始位元組沒有就直接結束,不載入 json/re/logging。
"""
from __future__ import annotations

import sys

_RAW: bytes | None = None
if __name__ == "__main__":
    _RAW = sys.stdin.buffer.read()
    if b"memory" not in _RAW.lower() and b"\\u00" not in _RAW:
        sys.exit(0)

import datetime as dt  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memory_common as mc  # noqa: E402

LOG = mc.get_logger("read_hook")
QMD_TOOLS = {"mcp__qmd__get", "mcp__qmd__multi_get"}
RESPONSE_SCAN_CHARS = 4000  # qmd 回應只看開頭,避免筆記內文提到別的記憶路徑而誤報


def notices(names: list[str], today: dt.date) -> list[str]:
    """逐則檢查記憶筆的 frontmatter,產生提醒行。

    Args:
        names: 記憶筆檔名。
        today: 基準日。

    Returns:
        提醒行;沒有要提醒的就是空清單。
    """
    out: list[str] = []
    for name in names:
        text = mc.read_note(os.path.join(mc.MEMORY_DIR, name))
        if text is None:
            continue
        fm = mc.parse_frontmatter(text)
        target = mc.wikilink_target(fm.get("superseded_by"))
        if target:
            out.append(f"- {name} 已被取代:改讀 [[{target}]]"
                       f"({os.path.join(
                           mc.MEMORY_DIR, target if target.endswith('.md') else target + '.md'
                       )}),"
                       "不要引用這則舊內容。")
            continue
        review_by = mc.parse_date(fm.get("review_by"))
        verified = mc.verified_date(fm)
        if review_by and review_by < today:
            out.append(f"- {name} 已過 review_by {review_by.isoformat()}:引用前先查證,查證後更新 review_by。")
        elif mc.ages(fm) and (verified is None or (today - verified).days > mc.STALE_DAYS):
            when = verified.isoformat() if verified else "沒有日期"
            out.append(f"- {name} 查證日 {when}(超過 {mc.STALE_DAYS} 天):引用前先查證,"
                       "查證後在 frontmatter 補 verified_at。")
    return out


def main() -> int:
    """hook 進入點:讀 stdin,有提醒就輸出 additionalContext。"""
    data = mc.read_stdin_json(_RAW)
    tool = str(data.get("tool_name") or "")
    blob = json.dumps(data.get("tool_input") or {}, ensure_ascii=False)
    if tool in QMD_TOOLS:
        blob += json.dumps(
            data.get("tool_response") or "", ensure_ascii=False
        )[:RESPONSE_SCAN_CHARS]
    names = mc.memory_names(blob)
    if not names:
        return 0
    lines = notices(names, dt.date.today())
    if lines:
        mc.emit_context("PostToolUse", "〔記憶時效〕\n" + "\n".join(lines))
        LOG.info("提醒 %s", ",".join(names))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 — hook 必須 fail-open,任何例外都不能擋住工具結果
        mc.get_logger("read_hook").exception("read_hook 失敗")
        sys.exit(0)
