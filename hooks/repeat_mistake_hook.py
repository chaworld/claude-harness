"""repeat_mistake_hook.py -- 重複踩坑提醒 hook。

設計:docs\\designs\\2026-12-02-hook-python-改寫.md。命令列參數沿用 .ps1 的拼法:
  -Mode Unlock (PreToolUse, Bash|PowerShell):指令同時含 .unlock 與刪除動作
                       -> stdout 輸出 additionalContext 提醒(只提醒不擋,L251 L253)。
  -HitsLog <路徑>:命中紀錄(jsonl)檔;空字串表示不寫。
快速路徑:原始位元組沒有 .unlock 就直接結束,不載入 json/re。
原本的 -Mode Bang(Stop,`!` 前綴提醒)2026-12-24 停用:30 天命中 0 次。
Mode 的值分大小寫(與 .ps1 的 -cne 相同),其他值一律 exit 0。
任何例外 fail-open(exit 0、不輸出)。只用標準庫。
"""
import sys

_RAW = None
if __name__ == '__main__':
    _RAW = sys.stdin.buffer.read()
    # \xe2\x84\xaa 是 U+212A:str.lower() 會變成 k,bytes.lower() 不會
    if (b'.unlock' not in _RAW.lower() and b'\\u' not in _RAW
            and b'\xe2\x84\xaa' not in _RAW):
        sys.exit(0)

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402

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
        if mode != 'Unlock':
            return 0
        data = sys.stdin.buffer.read() if _RAW is None else _RAW
        raw = data.decode('utf-8', errors='replace')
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
        return _run_unlock(payload, session_id, hits_log)
    except Exception:  # noqa: BLE001 -- 設計規定 fail-open:出錯就放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
