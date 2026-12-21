"""leftover_process_hook.py -- SessionStart / Stop hook。

session 結束前提醒「本 session 期間啟動、仍活著、很可能被工作遺留」的行程。
  -Mode Start(SessionStart):記下當下時間與所有行程 PID,存到 <StateDir>\\<session_id>.json;
      source 為 resume/compact 且狀態檔已存在時不覆蓋。不輸出任何 stdout。
  -Mode Stop(Stop):找出遺留行程;有 -> 清單寫 stderr 並 exit 2;其餘一律 exit 0。
      stop_hook_active=true 直接 exit 0;同一個 PID 提醒過一次就記進狀態檔,不再提醒。
  -StateDir <路徑>:狀態檔資料夾,預設 %TEMP%\\claude-leftover。
  -ProcessSource <路徑>:測試用的假行程清單(JSON 陣列);不帶就查真實行程。
  -ConsoleBurst <數字>:OpenConsole 爆量門檻,預設 20;不是整數就用 20。
判定(對應 41-lessons.md):
  L130 Office COM 孤兒:WINWORD/EXCEL/POWERPNT/MSACCESS/VISIO,啟動時間晚於 session 開始,
       且沒有主視窗(有視窗的是使用者自己開的,不報)。
  L172 主控台視窗洪水:session 開始後新啟動的 OpenConsole 數量 >= 門檻。
任何例外 fail-open(exit 0、不輸出)。只用標準庫;真實行程用 ctypes 呼叫 Win32 API 查詢。
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Any

OFFICE_NAMES = ('WINWORD', 'EXCEL', 'POWERPNT', 'MSACCESS', 'VISIO')
DEFAULT_BURST = 20
MAX_SHOWN = 15

EXE_SUFFIX_RX = re.compile(r'\.exe$', re.IGNORECASE)
UNSAFE_SID_RX = re.compile(r'[^\w.\-]')
BURST_RX = re.compile(r'^\s*([+-]?[0-9]+)\s*$')
ISO_RX = re.compile(
    r'^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)(?:\.(\d+))?\s*(Z|[+-]\d\d:?\d\d)?$',
    re.IGNORECASE,
)
FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)

WHY_OFFICE = 'L130 無視窗的 Office 行程(疑似 COM 孤兒)'
HEADER = 'leftover-process: 本 session 開始後啟動、仍在執行的疑似遺留行程:'
FOOTER = (
    '處理:先確認不是你自己開的,再用 Stop-Process -Id <PID> 關閉'
    '(Office 孤兒優先用 COM 的 Quit() 正常收掉)。'
    '這些可能屬於平行 session 或使用者自己開的程式,確認後再關;每個 PID 只提醒一次。'
)


def _parse_args(argv: list[str]) -> dict[str, str]:
    """解析 PowerShell 風格的命令列(-Mode X 這類成對參數;參數名不分大小寫)。

    Args:
        argv: 不含腳本名的參數。

    Returns:
        參數名(小寫、去掉開頭的 -)對應到值的字典。
    """
    parsed: dict[str, str] = {}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token.startswith('-') and index + 1 < len(argv):
            parsed[token[1:].lower()] = argv[index + 1]
            index += 2
        else:
            index += 1
    return parsed


def _parse_burst(text: str) -> int:
    """解析 -ConsoleBurst,規則比照 .NET 的 int.TryParse:失敗就用預設值。

    只接受前後可有空白、可帶正負號的 ASCII 十進位整數,且要落在 32 位元整數範圍內;
    python 的 int() 另外接受底線分隔與任意大的數字,這裡不接受。

    Args:
        text: 命令列給的字串。

    Returns:
        門檻值;字串不合規則時回傳 DEFAULT_BURST。
    """
    match = BURST_RX.match(text)
    if match is None:
        return DEFAULT_BURST
    value = int(match.group(1))
    if not -2147483648 <= value <= 2147483647:
        return DEFAULT_BURST
    return value


def _to_utc(value: Any) -> datetime:
    """把 ISO 8601 時間字串轉成 UTC 時間;沒帶時區的當成本地時間。

    Args:
        value: 時間字串(例如 .NET 的 'o' 格式),或已經是 datetime。

    Returns:
        帶 UTC 時區的 datetime。

    Raises:
        ValueError: 字串不是可辨識的 ISO 8601 格式。
    """
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    match = ISO_RX.match(str(value).strip())
    if match is None:
        raise ValueError(f'無法解析時間: {value!r}')
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    fraction = (match.group(7) or '')[:6].ljust(6, '0')
    naive = datetime(year, month, day, hour, minute, second, int(fraction))
    zone = match.group(8)
    if zone is None:
        return naive.astimezone(timezone.utc)
    if zone.upper() == 'Z':
        return naive.replace(tzinfo=timezone.utc)
    digits = zone[1:].replace(':', '')
    offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    if zone[0] == '-':
        offset = -offset
    return naive.replace(tzinfo=timezone(offset)).astimezone(timezone.utc)


def _format_roundtrip(moment: datetime) -> str:
    """輸出 .NET 'o' 格式的 UTC 時間字串(7 位小數加 Z)。"""
    utc = moment.astimezone(timezone.utc)
    return utc.strftime('%Y-%m-%dT%H:%M:%S.') + f'{utc.microsecond:06d}0Z'


def _load_source(path: str) -> list[dict[str, Any]]:
    """讀測試用的假行程清單。

    Args:
        path: JSON 檔路徑,內容是物件陣列(或單一物件)。

    Returns:
        行程資料的清單。
    """
    with open(path, encoding='utf-8-sig') as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        return [data]
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _snapshot_processes() -> list[tuple[int, str]]:
    """用 Toolhelp 快照列出所有行程。

    Returns:
        (PID, 執行檔名) 的清單;呼叫失敗回傳空清單。
    """
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ('dwSize', wintypes.DWORD),
            ('cntUsage', wintypes.DWORD),
            ('th32ProcessID', wintypes.DWORD),
            ('th32DefaultHeapID', ctypes.c_size_t),
            ('th32ModuleID', wintypes.DWORD),
            ('cntThreads', wintypes.DWORD),
            ('th32ParentProcessID', wintypes.DWORD),
            ('pcPriClassBase', wintypes.LONG),
            ('dwFlags', wintypes.DWORD),
            ('szExeFile', wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    invalid = wintypes.HANDLE(-1).value
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot is None or snapshot == invalid:
        return []
    found: list[tuple[int, str]] = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append((int(entry.th32ProcessID), str(entry.szExeFile)))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def _start_time(pid: int) -> datetime | None:
    """查行程的啟動時間。

    Args:
        pid: 行程 ID。

    Returns:
        UTC 啟動時間;沒有權限或行程已結束回傳 None。
    """
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        ok = kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited),
            ctypes.byref(kernel), ctypes.byref(user)
        )
        if not ok:
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return FILETIME_EPOCH + timedelta(microseconds=ticks // 10)
    finally:
        kernel32.CloseHandle(handle)


def _main_windows(pids: set[int]) -> dict[int, int]:
    """找出指定行程的主視窗(判定方式比照 .NET 的 Process.MainWindowHandle)。

    主視窗 = 屬於該行程、沒有擁有者、且可見的第一個最上層視窗。

    Args:
        pids: 要查的行程 ID。

    Returns:
        有主視窗的 PID 對應到視窗代碼;沒有主視窗的 PID 不會出現在結果裡。
    """
    import ctypes
    from ctypes import wintypes

    if not pids:
        return {}
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL

    found: dict[int, int] = {}

    def on_window(hwnd: int, _lparam: int) -> bool:
        """EnumWindows 回呼:記錄有可見視窗的行程 PID。"""
        owner_pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
        pid = int(owner_pid.value)
        if pid in pids and pid not in found:
            if not user32.GetWindow(hwnd, 4) and user32.IsWindowVisible(hwnd):  # GW_OWNER = 4
                found[pid] = int(hwnd or 0)
        return True

    user32.EnumWindows(callback_type(on_window), 0)
    return found


def _real_processes(names: tuple[str, ...]) -> list[dict[str, Any]]:
    """查真實行程中名稱符合的項目(主視窗另外用 _main_windows 補)。

    Args:
        names: 行程名稱(不含 .exe,不分大小寫)。

    Returns:
        每筆含 Name、Id、StartTime(UTC datetime)的清單;讀不到啟動時間的行程跳過。
    """
    wanted = {name.upper() for name in names}
    result: list[dict[str, Any]] = []
    for pid, exe in _snapshot_processes():
        name = EXE_SUFFIX_RX.sub('', exe)
        if name.upper() not in wanted:
            continue
        started = _start_time(pid)
        if started is None:
            continue
        result.append({'Name': name, 'Id': pid, 'StartTime': started})
    return result


def _write_state(path: str, state: dict[str, Any]) -> None:
    """把狀態寫成 UTF-8(無 BOM)的 JSON 檔。"""
    with open(path, 'w', encoding='utf-8', newline='\n') as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)


def _is_true(value: Any) -> bool:
    """對應 PowerShell 的 `$x -eq $true`。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() == 'true'
    if isinstance(value, (int, float)):
        return value == 1
    return False


def run_start(payload: dict[str, Any], state_path: str, state_dir: str, source: str) -> int:
    """Start 模式:記下 session 開始時間與當下的 PID。

    Args:
        payload: stdin 的事件。
        state_path: 這個 session 的狀態檔路徑。
        state_dir: 狀態檔資料夾。
        source: 假行程清單路徑;空字串表示查真實行程。

    Returns:
        結束代碼,固定 0。
    """
    origin = str(payload.get('source') or '').lower()
    if origin in ('resume', 'compact') and os.path.exists(state_path):
        return 0
    if source:
        pids = [int(item['Id']) for item in _load_source(source)]
    else:
        pids = [pid for pid, _exe in _snapshot_processes()]
    os.makedirs(state_dir, exist_ok=True)
    _write_state(state_path, {
        'session_id': str(payload.get('session_id')),
        'started_at': _format_roundtrip(datetime.now(timezone.utc)),
        'pids': pids,
        'reminded': [],
    })
    return 0


def find_hits(procs: list[dict[str, Any]], started_at: datetime, burst: int,
              windows: dict[int, int] | None) -> list[dict[str, Any]]:
    """依 L130、L172 兩條規則找出疑似遺留的行程。

    Args:
        procs: 行程清單(Name、Id、StartTime,假清單另有 MainWindowHandle)。
        started_at: session 開始時間(UTC)。
        burst: OpenConsole 爆量門檻。
        windows: 真實行程的主視窗表;None 表示改讀每筆的 MainWindowHandle 欄位。

    Returns:
        命中清單,每筆含 Name、Id、Start、Why。
    """
    hits: list[dict[str, Any]] = []
    for proc in procs:
        name = EXE_SUFFIX_RX.sub('', str(proc.get('Name') or ''))
        if name.upper() not in OFFICE_NAMES:
            continue
        started = _to_utc(proc.get('StartTime'))
        if started <= started_at:
            continue
        pid = int(proc['Id'])
        handle = (
            windows.get(pid, 0) if windows is not None
            else int(proc.get('MainWindowHandle') or 0)
        )
        if handle != 0:
            continue
        hits.append({'Name': name, 'Id': pid, 'Start': started, 'Why': WHY_OFFICE})

    consoles = [
        proc for proc in procs
        if EXE_SUFFIX_RX.sub('', str(proc.get('Name') or '')).lower() == 'openconsole'
        and _to_utc(proc.get('StartTime')) > started_at
    ]
    if len(consoles) >= burst:
        why = f'L172 主控台爆量({len(consoles)} 個)'
        for proc in consoles:
            hits.append({
                'Name': 'OpenConsole', 'Id': int(proc['Id']),
                'Start': _to_utc(proc.get('StartTime')), 'Why': why,
            })
    return hits


def run_stop(payload: dict[str, Any], state_path: str, source: str, burst: int) -> int:
    """Stop 模式:有沒提醒過的遺留行程就寫 stderr 並回 2。

    Args:
        payload: stdin 的事件。
        state_path: 這個 session 的狀態檔路徑。
        source: 假行程清單路徑;空字串表示查真實行程。
        burst: OpenConsole 爆量門檻。

    Returns:
        結束代碼:0 沒事、2 有遺留行程要提醒。
    """
    if _is_true(payload.get('stop_hook_active')):
        return 0
    if not os.path.exists(state_path):
        return 0
    with open(state_path, encoding='utf-8-sig') as handle:
        state = json.load(handle)
    started_at = _to_utc(state.get('started_at'))
    raw_reminded = state.get('reminded')
    if raw_reminded is None:
        raw_reminded = []
    elif not isinstance(raw_reminded, list):
        raw_reminded = [raw_reminded]
    reminded = [str(item) for item in raw_reminded]

    if source:
        procs = _load_source(source)
        windows: dict[int, int] | None = None
    else:
        procs = _real_processes(OFFICE_NAMES + ('OpenConsole',))
        candidates = {
            int(proc['Id']) for proc in procs
            if str(proc['Name']).upper() in OFFICE_NAMES and proc['StartTime'] > started_at
        }
        windows = _main_windows(candidates)

    hits = find_hits(procs, started_at, burst, windows)
    fresh = [hit for hit in hits if str(hit['Id']) not in reminded]
    if not fresh:
        return 0

    state['reminded'] = reminded + [str(hit['Id']) for hit in fresh]
    _write_state(state_path, state)

    shown = fresh[:MAX_SHOWN]
    lines = [
        '  {0}  PID {1}  啟動 {2}  ({3})'.format(
            hit['Name'], hit['Id'],
            hit['Start'].astimezone().strftime('%Y-%m-%d %H:%M:%S'), hit['Why'],
        )
        for hit in shown
    ]
    more = f'\n  ...另有 {len(fresh) - len(shown)} 個未列出' if len(fresh) > len(shown) else ''
    message = HEADER + '\n' + '\n'.join(lines) + more + '\n' + FOOTER
    sys.stderr.buffer.write((message + '\n').encode('utf-8'))
    sys.stderr.buffer.flush()
    return 2


def main() -> int:
    """hook 進入點;任何例外都放行(fail-open)。

    Returns:
        結束代碼:0 放行、2 有遺留行程要提醒。
    """
    try:
        args = _parse_args(sys.argv[1:])
        mode = args.get('mode', 'Stop').lower()
        if mode not in ('start', 'stop'):
            return 0
        burst = _parse_burst(args.get('consoleburst', str(DEFAULT_BURST)))
        state_dir = args.get('statedir') or os.path.join(
            os.environ.get('TEMP') or tempfile.gettempdir(), 'claude-leftover'
        )
        source = args.get('processsource', '')

        raw = sys.stdin.buffer.read().decode('utf-8-sig', errors='replace')
        if not raw:
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return 0
        session_id = payload.get('session_id')
        if session_id is None or str(session_id) == '':
            return 0
        safe = UNSAFE_SID_RX.sub('_', str(session_id))
        state_path = os.path.join(state_dir, safe + '.json')

        if mode == 'start':
            return run_start(payload, state_path, state_dir, source)
        return run_stop(payload, state_path, source, burst)
    except Exception:  # noqa: BLE001 -- 設計規定:未預期例外一律放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
