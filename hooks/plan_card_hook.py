"""plan_card_hook.py -- PreToolUse hook(Edit|Write|NotebookEdit)。

使用者交代新工作後,第一次改檔前還沒輸出計畫卡,就提醒一次(CLAUDE.md 第 12 條)。
只提醒、不擋。太短的訊息(「繼續」「好」)視為延續上一件工作。
子代理、暫存檔、記憶與進度檔不提醒。讀不到紀錄或任何例外都放行(exit 0、不輸出)。
"""
import json
import os
import re
import sys

EDITS: tuple[str, ...] = ('Edit', 'Write', 'NotebookEdit')
CARD: re.Pattern[str] = re.compile(r'【(?:派工)?計畫(?:\s*v\d+)?】|【派工計畫')
SKIP_PATH: re.Pattern[str] = re.compile(
    r'\\appdata\\local\\temp\\|\\scratchpad\\|\\memory\\|\\claude memory\\'
    r'|\\progress\\|\\agent-logs\\')
SHORT: int = 15
TAIL_BYTES: int = 8 * 1024 * 1024
MESSAGE: str = (
    '提醒:這件工作還沒有計畫卡(CLAUDE.md 第 12 條)。請在下一段回覆補上再繼續:'
    '【計畫】工作名稱/做完你會看到/怎麼證明/不能弄壞/我的假設(含不做的)/步驟。'
    '單檔小修寫一行「【計畫】改什麼 → 怎麼驗」就好。(只是提醒,這次改檔不會被擋;剛剛已經寫過就忽略。)')


def counts(path: object) -> bool:
    """這個檔案算不算「動工」;暫存、記憶、進度檔不算。"""
    text = str(path or '').replace('/', '\\').lower()
    return bool(text) and not SKIP_PATH.search(text)


def tail_lines(path: str) -> list[bytes]:
    """讀檔尾最多 TAIL_BYTES,由新到舊排列;被切斷的第一行丟掉。"""
    with open(path, 'rb') as handle:
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - TAIL_BYTES)
        handle.seek(start)
        lines = handle.read().split(b'\n')
    return (lines[1:] if start else lines)[::-1]


def blocks(row: dict) -> list[dict]:
    """取出訊息的內容區塊;純文字包成一個 text 區塊。"""
    content = (row.get('message') or {}).get('content')
    if isinstance(content, str):
        return [{'type': 'text', 'text': content}]
    return [b for b in content or [] if isinstance(b, dict)]


def needs_card(lines: list[bytes], tool_use_id: str) -> bool:
    """由新到舊找:先遇到計畫卡或更早的改檔就不提醒,遇到使用者交代工作的訊息就提醒。"""
    for raw in lines:
        if b'"assistant"' not in raw and b'"human"' not in raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get('isSidechain'):
            continue
        if row.get('type') == 'assistant':
            for block in blocks(row):
                if block.get('type') == 'text' and CARD.search(str(block.get('text'))):
                    return False
                if (block.get('type') == 'tool_use' and block.get('name') in EDITS
                        and block.get('id') != tool_use_id
                        and counts((block.get('input') or {}).get('file_path')
                                   or (block.get('input') or {}).get('notebook_path'))):
                    return False
        elif row.get('type') == 'user' and (row.get('origin') or {}).get('kind') == 'human':
            text = ''.join(str(b.get('text') or '') for b in blocks(row))
            if len(text.strip()) >= SHORT:
                return True
    return False


def main() -> int:
    """從 stdin 讀事件,需要時輸出提醒。"""
    try:
        event = json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
        given = event.get('tool_input') or {}
        if (event.get('agent_id') or event.get('tool_name') not in EDITS
                or not counts(given.get('file_path') or given.get('notebook_path'))):
            return 0
        lines = tail_lines(event['transcript_path'])
        if needs_card(lines, str(event.get('tool_use_id') or '')):
            out = {'hookSpecificOutput': {
                'hookEventName': 'PreToolUse', 'additionalContext': MESSAGE}}
            sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode('utf-8'))
    except Exception:  # noqa: BLE001  提醒用的 hook 壞掉時不能影響改檔
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
