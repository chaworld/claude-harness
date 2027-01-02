"""Claude Code status line，附額度（rate_limits）快取。

除了一般狀態，額外把 5h/7d 額度存進快取檔，讓新 session 尚未收到 API 回應、
或某次更新沒帶 rate_limits 時，進度條仍能顯示，且多個 session 之間共用最新讀數。

stdout 只輸出狀態列；診斷訊息只寫 log 檔。
"""
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Any

# errors='replace'：stdin 可能帶孤立 surrogate（如 JSON 的 "\ud800"），UTF-8 無法編碼，
# 以 ? 取代而非拋例外；一般字元的輸出位元組不受影響
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

DEFAULT_CACHE_PATH = os.path.expanduser('~/.claude/statusline-cache/rate_limits.json')
CACHE_ENV_VAR = 'CLAUDE_STATUSLINE_CACHE'
SAME_WINDOW_SECONDS = 60
WINDOWS = ('five_hour', 'seven_day')
LOG_MAX_BYTES = 100_000
LOG_BACKUP_COUNT = 1
GIT_TIMEOUT_SECONDS = 2
MAX_PERCENT = 1000
MIN_RESET_EPOCH = 946_684_800  # 2000-01-01 UTC
MAX_RESET_EPOCH = 4_102_444_800  # 2100-01-01 UTC

GREEN = '\033[32m'
ORANGE = '\033[33m'
RED = '\033[31m'
WHITE = '\033[37m'
RESET = '\033[0m'

# 單一額度視窗：{'used_percentage': 數值或 None, 'resets_at': epoch 秒或 None}
Window = dict[str, Any]

logger = logging.getLogger('statusline')
# 先掛 NullHandler 並關閉 propagate：即使 setup_logging 之前或之中出錯，logging 也不會
# 退回 lastResort 把訊息寫到 stderr
logger.addHandler(logging.NullHandler())
logger.propagate = False


def setup_logging(cache_path: str) -> None:
    """設定只寫檔的 logger（絕不寫 stdout）。

    Args:
        cache_path: 快取檔路徑；log 檔放在同一目錄。
    """
    logging.raiseExceptions = False  # log 寫入失敗時不可把 traceback 印到 stderr
    logger.setLevel(logging.INFO)
    try:
        log_dir = os.path.dirname(cache_path) or '.'
        os.makedirs(log_dir, exist_ok=True)
        handler = RotatingFileHandler(
            os.path.join(log_dir, 'statusline.log'),
            maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT,
            encoding='utf-8', delay=True,
        )
    except OSError:
        # log 檔本身不可用，已無處可記；模組層已掛 NullHandler，不會退回 stderr
        return
    handler.setFormatter(logging.Formatter(
        '%(asctime)s %(levelname)s %(name)s %(filename)s:%(lineno)d %(message)s'))
    logger.addHandler(handler)


def make_bar(pct: int) -> str:
    """畫 10 格彩色進度條。

    Args:
        pct: 0-100 的整數百分比。

    Returns:
        含 ANSI 色碼的進度條字串。
    """
    if pct <= 50:
        color = GREEN
    elif pct <= 70:
        color = ORANGE
    else:
        color = RED
    filled = pct // 10
    return color + '▰' * filled + WHITE + '▱' * (10 - filled) + RESET


def parse_reset(value: Any) -> float | None:
    """把 resets_at 轉成 epoch 秒，支援數字、數字字串與 ISO 8601。

    Args:
        value: 原始 resets_at 值。

    Returns:
        epoch 秒；無法解析回傳 None。
    """
    if value is None or isinstance(value, bool):
        return None
    result: float | None = None
    if isinstance(value, (int, float)):
        try:
            result = float(value)
        except OverflowError:
            result = None  # 超大整數無法轉 float，視同缺值
    elif isinstance(value, str):
        text = value.strip()
        try:
            result = float(text)
        except ValueError:
            try:
                dt = datetime.fromisoformat(text.replace('Z', '+00:00'))
                if dt.tzinfo is None:
                    dt = dt.astimezone()
                result = dt.timestamp()
            except (ValueError, OverflowError, OSError):
                result = None
    if result is not None and not (MIN_RESET_EPOCH <= result <= MAX_RESET_EPOCH):
        # 同時擋掉 inf/nan（比較為 False）與不合理的時間戳
        logger.debug('resets_at 非有限或超出 2000-2100 年範圍，視為缺值：%r', value)
        return None
    return result


def valid_percent(value: Any) -> int | float | None:
    """驗證百分比：只接受有限的 int/float（排除 bool），且 0 ≤ 值 ≤ MAX_PERCENT。

    Args:
        value: 原始百分比值。

    Returns:
        通過驗證的原值；否則回傳 None（視為缺值）。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not (0 <= value <= MAX_PERCENT):
        logger.debug('百分比非有限或超出 0-%d 範圍，視為缺值：%r', MAX_PERCENT, value)
        return None
    return value


def normalize_window(raw: Any) -> Window:
    """把單一視窗資料正規化為 {used_percentage, resets_at}（缺值為 None）。

    Args:
        raw: stdin 或快取中的視窗 dict。

    Returns:
        正規化後的視窗。
    """
    if not isinstance(raw, dict):
        raw = {}
    pct = valid_percent(raw.get('used_percentage'))
    reset = parse_reset(raw.get('resets_at'))
    if reset is not None and reset == int(reset):
        reset = int(reset)
    return {'used_percentage': pct, 'resets_at': reset}


def empty_windows() -> dict[str, Window]:
    """回傳所有視窗皆無資料的預設值。

    Returns:
        各視窗的空白正規化資料。
    """
    return {w: normalize_window(None) for w in WINDOWS}


def merge_window(live: Window, cached: Window) -> Window:
    """合併 stdin 與快取的單一視窗。

    只有一方有百分比就用那一方；任一方缺 resets_at 時以 stdin 為準；重置時間相差
    超過 SAME_WINDOW_SECONDS 視為不同視窗而取較晚者，否則取百分比較高者。

    Args:
        live: stdin 的正規化視窗。
        cached: 快取的正規化視窗。

    Returns:
        合併後的視窗。
    """
    if live['used_percentage'] is None:
        return cached if cached['used_percentage'] is not None else live
    if cached['used_percentage'] is None:
        return live
    live_reset, cached_reset = live['resets_at'], cached['resets_at']
    if live_reset is None or cached_reset is None:
        return live
    if abs(live_reset - cached_reset) > SAME_WINDOW_SECONDS:
        return live if live_reset > cached_reset else cached
    return live if live['used_percentage'] >= cached['used_percentage'] else cached


def load_cache(path: str) -> dict[str, Window]:
    """讀快取；任何錯誤都視為沒有快取。

    Args:
        path: 快取檔路徑。

    Returns:
        各視窗的正規化資料。
    """
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        # 首次執行或從未收到額度資料時一定會發生，用 debug 避免每次刷新都寫 log
        logger.debug('快取檔不存在，視為無快取：%s', path)
        return empty_windows()
    except (OSError, ValueError) as exc:
        logger.warning('讀取快取失敗，視為無快取：%s', exc)
        return empty_windows()
    if not isinstance(data, dict):
        logger.warning('快取格式不是 dict，視為無快取')
        return empty_windows()
    windows = {w: normalize_window(data.get(w)) for w in WINDOWS}
    for name, window in windows.items():
        if window['resets_at'] is None and window['used_percentage'] is not None:
            # 沒有有效重置時間的快取值永遠不會過期，會一直顯示過時數字，故捨棄
            logger.debug('快取視窗 %s 缺有效 resets_at，捨棄', name)
            windows[name] = normalize_window(None)
    return windows


def save_cache(path: str, data: dict[str, Window]) -> None:
    """原子寫入快取（暫存檔 + os.replace）；失敗只記 log。

    Args:
        path: 快取檔路徑。
        data: 要寫入的各視窗資料。
    """
    tmp = f'{path}.{os.getpid()}.tmp'
    try:
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as exc:
        logger.warning('寫入快取失敗：%s', exc)
        try:
            os.remove(tmp)
        except OSError as cleanup_exc:
            # 失敗點若在建立暫存檔之前，暫存檔本來就不存在
            logger.debug('清除暫存檔失敗：%s', cleanup_exc)


def resolve_rate_limits(live_rl: Any, cache_path: str, now: float) -> dict[str, Window]:
    """合併 stdin 與快取、必要時寫回，並套用「已過重置時間」規則。

    Args:
        live_rl: stdin 的 rate_limits。
        cache_path: 快取檔路徑。
        now: 目前 epoch 秒。

    Returns:
        顯示用視窗資料；已過期的視窗為 0% 且 resets_at 為 None。
    """
    if not isinstance(live_rl, dict):
        live_rl = {}
    cached = load_cache(cache_path)
    merged = {w: merge_window(normalize_window(live_rl.get(w)), cached[w]) for w in WINDOWS}
    # 只持久化有百分比且有效 resets_at 的視窗；否則保留快取原值，避免壞值或 null 蓋掉好資料
    persisted = {
        w: m if m['used_percentage'] is not None and m['resets_at'] is not None else cached[w]
        for w, m in merged.items()
    }
    if persisted != cached:
        save_cache(cache_path, persisted)
    shown: dict[str, Window] = {}
    for name, window in merged.items():
        reset = window['resets_at']
        if window['used_percentage'] is not None and reset is not None and reset <= now:
            shown[name] = {'used_percentage': 0, 'resets_at': None}
        else:
            shown[name] = window
    return shown


def read_payload() -> dict[str, Any]:
    """讀取 Claude Code 從 stdin 傳入的 JSON。

    以位元組讀入再用 UTF-8 解碼：sys.stdin 在 Windows 預設用系統編碼（如 cp950）
    與 surrogateescape，會把 UTF-8 中文或壞位元組變成孤立 surrogate；這裡改用
    errors='replace'，非 UTF-8 位元組一律變成 U+FFFD。

    Returns:
        解析後的 dict；無法解析或頂層不是物件時回傳空 dict。
    """
    try:
        raw = sys.stdin.buffer.read()
    except OSError as exc:
        logger.warning('讀取 stdin 失敗，視為空輸入：%s', exc)
        return {}
    try:
        payload = json.loads(raw.decode('utf-8', errors='replace'))
    except ValueError as exc:
        logger.warning('stdin 無法解析為 JSON，視為空輸入：%s', exc)
        return {}
    return payload if isinstance(payload, dict) else {}


def model_display_name(raw: Any) -> str:
    """取出模型顯示名稱，並去掉「 (1M context)」這類後綴。

    Args:
        raw: stdin 的 model 欄位（dict 或字串）。

    Returns:
        顯示名稱；沒有時為空字串。
    """
    if not raw:
        return ''
    if isinstance(raw, dict):
        name = raw.get('display_name') or raw.get('name') or ''
    else:
        name = str(raw)
    return re.sub(r' \([^)]*context\)', '', name)


def run_git(cwd: str, *args: str) -> str | None:
    """在 cwd 執行一個 git 子命令。

    Args:
        cwd: 執行 git 的目錄。
        *args: git 子命令與參數。

    Returns:
        成功時的 stdout；結束碼非 0 或無法執行時回傳 None。
    """
    try:
        result = subprocess.run(
            ['git', '-C', cwd, *args],
            capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # 找不到 git 或大型 repo 逾時會在每次刷新重複發生，用 debug 避免灌爆 log
        logger.debug('git %s 執行失敗：%s', ' '.join(args), exc)
        return None
    return result.stdout if result.returncode == 0 else None


def git_state(cwd: str) -> tuple[str, int]:
    """取得目前分支名稱與未提交變更數。

    Args:
        cwd: 工作目錄。

    Returns:
        (分支名稱, 變更檔數)；不是目錄或取不到時為 ('', 0)。
    """
    if not (cwd and os.path.isdir(cwd)):
        return '', 0
    branch = (run_git(cwd, 'rev-parse', '--abbrev-ref', 'HEAD') or '').strip()
    porcelain = run_git(cwd, 'status', '--porcelain') or ''
    dirty_count = sum(1 for line in porcelain.splitlines() if line.strip())
    return branch, dirty_count


def format_reset_clock(epoch: float) -> str | None:
    """把重置時間轉成本地時區的 HH:MM。

    Args:
        epoch: 重置時間（epoch 秒）。

    Returns:
        HH:MM 字串；超出平台可表示的時間範圍時回傳 None。
    """
    try:
        local = datetime.fromtimestamp(int(epoch), tz=timezone.utc).astimezone()
        return local.strftime('%H:%M')
    except (OverflowError, OSError, ValueError) as exc:
        logger.warning('5h 重置時間無法轉成時刻，略過顯示：%r（%s）', epoch, exc)
        return None


def build_info_line(cwd: str, model_name: str, five_hour_reset: float | None) -> str:
    """組第一行：目錄（分支） | 模型 | 5h 重置時刻 | 未提交變更數。

    Args:
        cwd: 工作目錄。
        model_name: 模型顯示名稱。
        five_hour_reset: 5h 視窗重置時間（epoch 秒）；None 表示不顯示時刻。

    Returns:
        以「 | 」串接的第一行；各段皆缺時為空字串。
    """
    short_dir = os.path.basename(cwd) if cwd else ''
    branch, dirty_count = git_state(cwd)
    parts = []
    if short_dir:
        parts.append(f'{short_dir} ({branch})' if branch else short_dir)
    if model_name:
        clock = format_reset_clock(five_hour_reset) if five_hour_reset else None
        parts.append(model_name if clock is None else f'{model_name} | {clock}')
    if dirty_count:
        parts.append(f'{RED}{dirty_count} changed{RESET}')
    return ' | '.join(parts)


def build_usage_line(
    ctx: float | None, five_hour: float | None, seven_day: float | None
) -> str:
    """組第二行：context、5h、7d 用量進度條，缺值者略過。

    Args:
        ctx: context window 使用百分比。
        five_hour: 5 小時額度使用百分比。
        seven_day: 7 天額度使用百分比。

    Returns:
        以「 | 」串接的進度條；三者皆缺時為空字串。
    """
    bars = []
    for label, value in (('ctx', ctx), ('5h', five_hour), ('7d', seven_day)):
        if value is not None:
            pct = round(value)
            bars.append(f'{label}: {make_bar(pct)} {pct}%')
    return ' | '.join(bars)


def main() -> None:
    """讀 stdin、組出狀態列並輸出。

    最外層刻意捕捉 Exception：status line 必須「永不崩潰」，這是最後防線，
    正常情況不會觸發。此處是使用者「只 catch 具體例外」守則的刻意例外，
    因為任何未預期錯誤都不該讓狀態列變空白並把 traceback 印到 stderr；
    例外一律以 logger.exception 記進 log 檔，並以 exit 0 結束。
    寫出與 flush 也在防線內：輸出端的錯誤同樣不可外洩到 stderr。
    """
    try:
        sys.stdout.write(build_status())
        sys.stdout.flush()
    except Exception:  # noqa: BLE001  最後防線，見 docstring
        logger.exception('組出或寫出狀態列時發生未預期錯誤')


def build_status() -> str:
    """讀 stdin 並組出完整狀態列字串。

    Returns:
        狀態列文字（可能含換行與 ANSI 色碼）。
    """
    cache_path = os.environ.get(CACHE_ENV_VAR) or DEFAULT_CACHE_PATH
    setup_logging(cache_path)
    payload = read_payload()

    workspace = payload.get('workspace') or {}
    cwd = workspace.get('current_dir') or payload.get('cwd') or ''
    model_name = model_display_name(payload.get('model'))
    context_window = payload.get('context_window') or {}

    try:
        shown = resolve_rate_limits(payload.get('rate_limits'), cache_path, time.time())
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        logger.exception('額度合併失敗：%s', exc)
        shown = empty_windows()

    ctx = valid_percent(context_window.get('used_percentage'))
    five_hour, seven_day = shown['five_hour'], shown['seven_day']
    info_line = build_info_line(cwd, model_name, five_hour['resets_at'])
    usage_line = build_usage_line(
        ctx, five_hour['used_percentage'], seven_day['used_percentage'])

    output = info_line
    if usage_line:
        output += '\n' + usage_line
    return output


if __name__ == '__main__':
    main()
