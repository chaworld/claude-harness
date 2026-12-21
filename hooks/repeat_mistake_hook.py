"""repeat_mistake_hook.py -- 重複踩坑提醒 hook。

設計:docs\\designs\\2026-12-02-hook-python-改寫.md。命令列參數沿用 .ps1 的拼法:
  -Mode Bang   (Stop):助手回覆裡出現給使用者的 `!` 前綴指令且內含 PowerShell 語法
                       -> stderr 提醒 + exit 2(L67 L80 L95 L142)。
  -Mode Unlock (PreToolUse, Bash|PowerShell):指令同時含 .unlock 與刪除動作
                       -> stdout 輸出 additionalContext 提醒(只提醒不擋,L251 L253)。
  -HitsLog <路徑>:命中紀錄(jsonl)檔;空字串表示不寫。
Mode 的值分大小寫(與 .ps1 的 -cne 相同),其他值一律 exit 0。
任何例外 fail-open(exit 0、不輸出)。只用標準庫。
"""
import json
import os
import re
import sys

_TAIL_BYTES = 512 * 1024
_SHORT_LEN = 80
_REPLACEMENT = chr(0xFFFD)
_BOM = chr(0xFEFF)
_LS = chr(0x2028)
_PS = chr(0x2029)

# .NET 的 \s 與 String.Trim() 認定的空白字元(Python 的 \s 還多了 \x1c-\x1f,所以不直接用)。
_WS_CP = (0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0x85, 0xA0, 0x1680, 0x2028, 0x2029, 0x202F,
          0x205F, 0x3000) + tuple(range(0x2000, 0x200B))
_WS_CHARS = ''.join(chr(c) for c in _WS_CP)
_WS = ''.join('\\x%02x' % c if c < 0x100 else '\\' + 'u%04x' % c for c in _WS_CP)
_S = '[' + _WS + ']'

# ---- 正規表示式(逐條對應 .ps1) ----
_CMDLET = '(Get|Set|New|Remove|Select|Add|Test|Copy|Move|Invoke|Start|Stop|Out)-[A-Z][a-z]+'
_RE_BANG_LINE = '^' + _S + '*!' + _S + '?(' + _CMDLET + r'|\$env:)'
_RE_BANG_INLINE = '`' + _S + '*!' + _S + '?(' + _CMDLET + r'|\$env:)'
_RE_FENCE = '^' + _S + '*(```|~~~)' + _S + '*([A-Za-z0-9_+-]*)'
_RE_SKIP_LANG = '^(?:powershell|pwsh|ps1|ps|psm1)$'
_RE_LINE_SPLIT = r'\r?\n'
_RE_ISOLATED_CWD = 'eval-cwd|bench-runs|-scratchpad-'
_RE_DELETE = '(?i)(^|[' + _WS + r';&|(])(rm|del|ri)' + _S + r'|\bunlink\b|Remove-Item'

_UNLOCK_CONTEXT = ('提醒:.unlock 是所有對話共用的全域鎖,不屬於單一 session。'
                   '刪除之前先用 list_sessions 確認沒有其他對話正在使用它(L251、L253);'
                   '確認沒有人用再刪。(這只是提醒,指令不會被擋。)')


def _utf8(text: str) -> bytes:
    """把字串編成 UTF-8;孤立的 surrogate 與 .NET 一樣換成 U+FFFD。

    Args:
        text: 要輸出的文字。

    Returns:
        UTF-8 位元組。
    """
    try:
        return text.encode('utf-8')
    except UnicodeEncodeError:
        return text.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace').encode('utf-8')


def _parse_args(argv: list[str]) -> dict[str, str]:
    """解析 PowerShell 風格的命令列(-Mode X、-HitsLog Y;參數名不分大小寫)。

    Args:
        argv: 不含腳本名的參數。

    Returns:
        小寫參數名對應的值;沒給的參數不會出現在結果裡。
    """
    parsed: dict[str, str] = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith('-') and len(arg) > 1:
            name, sep, inline = arg[1:].partition(':')
            if sep:
                parsed[name.lower()] = inline
            elif i + 1 < len(argv):
                parsed[name.lower()] = argv[i + 1]
                i += 1
        i += 1
    return parsed


def _default_hits_log() -> str:
    """預設命中紀錄路徑:%USERPROFILE%\\.claude\\docs\\metrics\\hook-hits.jsonl。"""
    home = os.environ.get('USERPROFILE') or os.path.expanduser('~')
    return os.path.join(home, '.claude', 'docs', 'metrics', 'hook-hits.jsonl')


def _pstr(value: object) -> str:
    """等同 PowerShell 的 [string] 轉型(缺值為空字串)。"""
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'True' if value else 'False'
    if isinstance(value, (str, int, float)):
        return str(value)
    return ''


def _jstr(obj: object, key: str) -> str:
    """取 JSON 物件的字串欄位;不是物件或欄位不是字串就回空字串。"""
    if isinstance(obj, dict):
        value = obj.get(key)
        if isinstance(value, str):
            return value
    return ''


def _json_compact(obj: object) -> str:
    """壓縮 JSON;U+2028/2029 比照 PowerShell 的 ConvertTo-Json 轉成 \\u 跳脫。"""
    text = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
    return text.replace(_LS, '\\u2028').replace(_PS, '\\u2029')


def _head(text: str, limit: int) -> str:
    """取前 limit 個 UTF-16 單位(等同 .NET Substring(0, n));孤立高位 surrogate 換成 U+FFFD。"""
    units = text.encode('utf-16-le', 'surrogatepass')
    if len(units) <= limit * 2:
        return text
    cut = units[:limit * 2].decode('utf-16-le', 'surrogatepass')
    if cut and 0xD800 <= ord(cut[-1]) <= 0xDBFF:
        cut = cut[:-1] + _REPLACEMENT
    return cut


def _write_hit_log(hits_log: str, hook_name: str, session_id: str, detail: str) -> None:
    """附加一行命中紀錄;HitsLog 為空字串或寫入失敗都靜默略過。"""
    try:
        if not hits_log:
            return
        directory = os.path.dirname(hits_log)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        stamp = now.strftime('%Y-%m-%dT%H:%M:%S') + '.%06d0Z' % now.microsecond
        record = {'ts': stamp, 'hook': hook_name, 'session_id': session_id, 'detail': detail}
        with open(hits_log, 'ab') as handle:
            handle.write(_utf8(_json_compact(record) + '\n'))
    except Exception:  # noqa: BLE001 -- 對應 .ps1 的 catch {}:紀錄失敗不影響 hook
        pass


def _read_tail_text(path: str, max_bytes: int) -> str:
    """讀檔案最後 max_bytes 位元組;切點落在行中間時丟掉第一個不完整行。"""
    with open(path, 'rb') as handle:
        handle.seek(0, 2)
        length = handle.tell()
        start = max(0, length - max_bytes)
        handle.seek(start)
        data = handle.read(length - start)
    text = data.decode('utf-8', errors='replace')
    if start > 0:
        newline = text.find('\n')
        text = text[newline + 1:] if newline >= 0 else ''
    return text


def _last_assistant_text(transcript_path: str) -> str:
    """讀 transcript 檔尾,回傳最後一筆 assistant 訊息裡所有 text 區塊串接的文字。"""
    if not transcript_path or not os.path.isfile(transcript_path):
        return ''
    lines = _read_tail_text(transcript_path, _TAIL_BYTES).split('\n')
    for line in reversed(lines):
        if 'assistant' not in line or '"text"' not in line:
            continue
        try:
            root = json.loads(line.strip(_WS_CHARS))
        except ValueError:
            continue
        if _jstr(root, 'type').lower() != 'assistant':
            continue
        message = root.get('message') if isinstance(root, dict) else None
        content = message.get('content') if isinstance(message, dict) else None
        if content is None:
            continue
        parts: list[str] = []
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if _jstr(item, 'type').lower() == 'text':
                    parts.append(_jstr(item, 'text') + '\n')
        joined = ''.join(parts)
        if joined:
            return joined
    return ''


def _find_bang_powershell(text: str) -> str | None:
    """找出給使用者的 `!` 前綴指令含 PowerShell 語法的那一行(已 Trim);沒有回 None。"""
    in_fence = False
    skip_fence = False
    for line in re.split(_RE_LINE_SPLIT, text, flags=re.IGNORECASE):
        fence = re.search(_RE_FENCE, line)
        if fence:
            if not in_fence:
                in_fence = True
                skip_fence = re.search(_RE_SKIP_LANG, fence.group(2), re.IGNORECASE) is not None
            else:
                in_fence = False
                skip_fence = False
            continue
        if in_fence and skip_fence:
            continue
        if re.search(_RE_BANG_LINE, line):
            return line.strip(_WS_CHARS)
        if re.search(_RE_BANG_INLINE, line):
            return line.strip(_WS_CHARS)
    return None


def _run_bang(payload: dict, session_id: str, hits_log: str) -> int:
    """Stop 事件:偵測 `!` 前綴 PowerShell 指令,命中則寫 stderr 並回 2。"""
    if payload.get('stop_hook_active') is True:
        return 0
    text = _pstr(payload.get('last_assistant_message'))
    if not text:
        text = _last_assistant_text(_pstr(payload.get('transcript_path')))
    if not text:
        return 0
    hit = _find_bang_powershell(text)
    if not hit:
        return 0
    short = _head(hit, _SHORT_LEN)
    _write_hit_log(hits_log, 'repeat-mistake-bang', session_id, short)
    message = ('repeat-mistake: 你剛才給使用者的 `!` 前綴指令含 PowerShell 語法(' + short + ')。\n'
               '`!` 前綴走 Bash,PowerShell cmdlet 在裡面會失敗;'
               '而且桌面 app 的 Code 分頁根本不會執行 `!` 指令(L67、L80、L95、L142)。\n'
               '請改寫:要使用者貼的指令放進 fenced bash 區塊(用 bash 語法),'
               '或明講請使用者自己開 PowerShell 視窗執行,不要再用 `!` 前綴。')
    sys.stderr.buffer.write(_utf8(message + '\n'))
    sys.stderr.buffer.flush()
    return 2


def _run_unlock(payload: dict, session_id: str, hits_log: str) -> int:
    """PreToolUse 事件:指令同時含 .unlock 與刪除動作時,輸出 additionalContext 提醒。"""
    tool_input = payload.get('tool_input')
    cmd = _pstr(tool_input.get('command')) if isinstance(tool_input, dict) else ''
    if not cmd or '.unlock' not in cmd.lower():
        return 0
    if not re.search(_RE_DELETE, cmd):
        return 0
    out = {'hookSpecificOutput': {'hookEventName': 'PreToolUse',
                                  'additionalContext': _UNLOCK_CONTEXT}}
    sys.stdout.buffer.write(_utf8(_json_compact(out)))
    sys.stdout.buffer.flush()
    _write_hit_log(hits_log, 'repeat-mistake-unlock', session_id, _head(cmd, _SHORT_LEN))
    return 0


def main() -> int:
    """hook 進入點:依 -Mode 讀 stdin 事件並處理;任何例外一律放行(exit 0)。"""
    try:
        args = _parse_args(sys.argv[1:])
        mode = args.get('mode', '')
        hits_log = args['hitslog'] if 'hitslog' in args else _default_hits_log()
        if mode not in ('Bang', 'Unlock'):
            return 0
        raw = sys.stdin.buffer.read().decode('utf-8', errors='replace')
        if raw[:1] == _BOM:
            raw = raw[1:]
        if not raw:
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return 0
        if re.search(_RE_ISOLATED_CWD, _pstr(payload.get('cwd')), re.IGNORECASE):
            return 0
        session_id = _pstr(payload.get('session_id'))
        if mode == 'Bang':
            return _run_bang(payload, session_id, hits_log)
        return _run_unlock(payload, session_id, hits_log)
    except Exception:  # noqa: BLE001 -- 設計規定 fail-open:出錯就放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
