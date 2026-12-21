"""bg_watch.py -- Stop hook (async + asyncRewake): wake Claude when a background task is stuck.

Why (41-lessons L313/L315;
design: C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-02-bg-task-watch.md):
  A background task's completion notification only fires when its process exits.  A task blocked
  forever (e.g. `cat` reading a stdin pipe that never closes) never notifies, and an idle session
  is never woken.  This hook runs in the background after each turn; on `exit 2` Claude Code wakes
  the session even when idle and shows stderr to Claude.

Flow: stdin JSON (session_id, transcript_path) -> pending background tasks from the transcript
  (design §B) -> claim a lock per task -> sample every INTERVAL seconds (design §C) -> exit 2 with a
  wake message when a task has been idle (no output change, no CPU / I/O / process-set change) for
  STALL * 2**wakes seconds; exit 0 when all tasks finished; exit 2 heartbeat at LIFETIME so the
  next Stop re-arms a watcher.
Fail-open: any unexpected exception -> exit 0.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import datetime

try:
    import psutil
except Exception:  # pragma: no cover - psutil missing: degrade to output-only (unmapped) watching
    psutil = None

STALL = float(os.environ.get('BGWATCH_STALL_SEC', '120'))
INTERVAL = float(os.environ.get('BGWATCH_INTERVAL_SEC', '15'))
LIFETIME = float(os.environ.get('BGWATCH_LIFETIME_SEC', '10500'))
UNMAPPED_STALL = STALL * 5
MAX_WAKES = 3
LOG_PATH = os.environ.get('BGWATCH_LOG') or r'C:\Users\USER\.claude\logs\bgtask.jsonl'
PS_EXE = r'C:\Program Files\Git\usr\bin\ps.exe'
SHELL_NAMES = {'bash.exe', 'cmd.exe', 'pwsh.exe', 'powershell.exe', 'sh.exe'}
CREATE_NO_WINDOW = 0x08000000

TASK_ID_RE = re.compile(r'<task-id>([A-Za-z0-9_-]+)</task-id>')
OUTPUT_RE = re.compile(r'Output is being written to: (\S+?\.output)')
NON_ALNUM = re.compile(r'[^a-z0-9]')
STIME_CLOCK = re.compile(r'^\d{1,2}:\d{2}(:\d{2})?$')


# ---------------------------------------------------------------- logging / state

def log(event: str, **kw: object) -> None:
    """寫一筆 jsonl log(失敗不影響 hook)。"""
    try:
        rec = {'ts': datetime.now().isoformat(timespec='seconds'), 'event': event}
        rec.update(kw)
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 512 * 1024:
            if os.path.exists(LOG_PATH + '.1'):
                os.replace(LOG_PATH + '.1', LOG_PATH + '.2')
            os.replace(LOG_PATH, LOG_PATH + '.1')
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except Exception:  # noqa: BLE001 -- log 寫入失敗不影響 hook(hook 必須 fail-open)
        pass


def load_json(path: str, default: object) -> object:
    """讀 JSON 檔,失敗回傳 default。"""
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path: str, obj: object) -> None:
    """寫 JSON 檔,失敗就略過。"""
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(obj, f)
    except Exception:  # noqa: BLE001 -- log 寫入失敗不影響 hook(hook 必須 fail-open)
        pass


def _self_identity() -> dict:
    if psutil is None:
        return {'pid': os.getpid(), 'create_time': 0}
    return {'pid': os.getpid(), 'create_time': psutil.Process().create_time()}


def lock_is_live(info: dict) -> bool:
    """A lock is live when its pid still runs and has the same create_time (guards PID reuse)."""
    try:
        pid = int(info.get('pid'))
        if psutil is None:
            return False
        return (psutil.pid_exists(pid)
                and abs(psutil.Process(pid).create_time()
                        - float(info.get('create_time'))) < 0.01)
    except Exception:
        return False


def acquire_lock(path: str) -> bool:
    """搶鎖檔;已有存活的持有者就回傳 False。"""
    if os.path.exists(path) and lock_is_live(load_json(path, {})):
        return False
    try:
        if os.path.exists(path):
            os.remove(path)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(_self_identity(), f)
        return True
    except OSError:
        return False


def release_lock(path: str) -> None:
    """釋放自己持有的鎖檔。"""
    try:
        if load_json(path, {}).get('pid') == os.getpid():
            os.remove(path)
    except Exception:  # noqa: BLE001 -- log 寫入失敗不影響 hook(hook 必須 fail-open)
        pass


# ---------------------------------------------------------------- transcript (design §B)

def parse_ts(s: object) -> float:
    """把 ISO 時間字串轉成 epoch 秒,失敗回傳現在時間。"""
    try:
        return datetime.fromisoformat(str(s).replace('Z', '+00:00')).timestamp()
    except Exception:
        return time.time()


def _text_of(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ' '.join(c.get('text', '') for c in content if isinstance(c, dict))
    return ''


class Task:
    def __init__(self, task_id, tool_use_id, tool, command, started_at, output_path):
        self.id = task_id
        self.tool_use_id = tool_use_id
        self.tool = tool
        self.command = command or ''
        self.started_at = started_at
        self.output_path = output_path


class TranscriptScanner:
    """Incrementally parses the transcript JSONL (only new bytes on each scan)."""

    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.partial = b''
        self.tool_uses = {}      # tool_use id -> (name, command, ts)
        self.tasks = {}          # task id -> Task
        self.done = set()        # task ids that got a <task-notification>
        self.stop_inputs = []    # json text of TaskStop inputs

    def scan(self) -> None:
        """讀入 transcript 的新增位元組並解析。"""
        try:
            with open(self.path, 'rb') as f:
                f.seek(self.offset)
                data = f.read()
                self.offset = f.tell()
        except OSError:
            return
        data = self.partial + data
        lines = data.split(b'\n')
        self.partial = lines.pop()
        for raw in lines:
            self._line(raw.decode('utf-8', errors='replace'))

    def _line(self, line: str) -> None:
        has_tag = '<task-id>' in line
        if not has_tag and '"tool_use"' not in line and 'backgroundTaskId' not in line:
            return
        try:
            d = json.loads(line)
        except Exception:
            return
        if not isinstance(d, dict):
            return
        if has_tag and d.get('type') != 'assistant':
            # notifications arrive as queue-operation / user lines; an assistant line quoting a tag
            # (a command, a test fixture) must not mark a task done
            self.done.update(TASK_ID_RE.findall(line))
        msg = d.get('message') or {}
        content = msg.get('content') if isinstance(msg, dict) else None
        if d.get('type') == 'assistant' and isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get('type') == 'tool_use':
                    name = c.get('name')
                    inp = c.get('input') or {}
                    if name in ('Bash', 'PowerShell'):
                        self.tool_uses[c.get('id')] = (
                            name, inp.get('command', ''), parse_ts(d.get('timestamp')))
                    elif name == 'TaskStop':
                        self.stop_inputs.append(json.dumps(inp, ensure_ascii=False))
        res = d.get('toolUseResult')
        if (d.get('type') == 'user' and isinstance(res, dict) and res.get('backgroundTaskId')
                and isinstance(content, list)):
            tid = str(res['backgroundTaskId'])
            for c in content:
                if isinstance(c, dict) and c.get('type') == 'tool_result':
                    tuid = c.get('tool_use_id')
                    m = OUTPUT_RE.search(_text_of(c.get('content')))
                    name, cmd, ts = self.tool_uses.get(
                        tuid, ('Bash', '', parse_ts(d.get('timestamp'))))
                    self.tasks[tid] = Task(tid, tuid, name, cmd, ts, m.group(1) if m else None)

    def is_done(self, task_id: str) -> bool:
        """該任務是否已收到通知或被 TaskStop。"""
        return task_id in self.done or any(task_id in s for s in self.stop_inputs)

    def pending(self) -> list[Task]:
        """尚未結束的任務。"""
        return [t for t in self.tasks.values() if not self.is_done(t.id)]


# ---------------------------------------------------------------- processes (design §C)

def find_root_pid() -> int | None:
    """找出 claude.exe 的 pid(可由環境變數覆寫)。"""
    env = os.environ.get('BGWATCH_ROOT_PID')
    if env:
        return int(env)
    if psutil is None:
        return None
    p = psutil.Process()
    while p is not None:
        try:
            if p.name().lower() == 'claude.exe':
                return p.pid
            p = p.parent()
        except psutil.Error:
            return None
    return None


def _norm(s: str) -> str:
    return NON_ALNUM.sub('', s.lower())


def map_shell(root_pid: int | None, task: Task) -> 'psutil.Process | None':
    """Find the root's direct child shell running this task (output path, else command prefix)."""
    if psutil is None or root_pid is None:
        return None
    try:
        children = psutil.Process(root_pid).children()
    except psutil.Error:
        return None
    out_name = os.path.basename(task.output_path).lower() if task.output_path else None
    key = _norm(task.command)[:48]
    best, best_gap = None, None
    for c in children:
        try:
            if c.name().lower() not in SHELL_NAMES:
                continue
            cl = ' '.join(c.cmdline())
            texts = [cl]
            for g in c.children(recursive=True):
                try:
                    texts.append(' '.join(g.cmdline()))
                except psutil.Error:  # noqa: BLE001 -- 程序已結束或無權限讀取,略過這一個
                    pass
            blob = ' '.join(texts)
            hit = (out_name and out_name in blob.lower()) or (len(key) >= 8 and key in _norm(blob))
            if not hit:
                continue
            gap = abs(c.create_time() - task.started_at)
            if best is None or gap < best_gap:
                best, best_gap = c, gap
        except psutil.Error:
            continue
    return best


def msys_table() -> list[tuple[int, int, int, int, str]]:
    """Rows of `ps -W`: (pid, ppid, pgid, winpid, command) for msys processes only."""
    if not os.path.exists(PS_EXE):
        return []
    try:
        out = subprocess.run(
            [PS_EXE, '-W'], capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW).stdout.decode('utf-8', errors='replace')
    except Exception:
        return []
    rows = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if parts and not parts[0].isdigit():
            parts = parts[1:]  # leading status flag column
        if len(parts) < 8 or not all(x.isdigit() for x in parts[:4]):
            continue
        # STIME is one field today (`13:05:19`) but two for older processes (`Nov 30`)
        cmd = ' '.join(parts[7:] if STIME_CLOCK.match(parts[6]) else parts[8:])
        if not cmd.startswith('/'):
            continue
        rows.append((int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]), cmd))
    return rows


def task_processes(shell: 'psutil.Process', table: list) -> dict[int, tuple[str, int | None]]:
    """Task processes as {winpid: (name, parent_winpid)}.

    Shell + psutil descendants + msys descendants of any msys member (msys children have broken
    Windows parent pids, so msys PPID links are used).
    """
    procs = {}
    try:
        procs[shell.pid] = (shell.name(), None)
        for g in shell.children(recursive=True):
            try:
                procs[g.pid] = (g.name(), g.ppid())
            except psutil.Error:  # noqa: BLE001 -- 程序已結束或無權限讀取,略過這一個
                pass
    except psutil.Error:
        return {}
    by_win = {r[3]: r for r in table}
    by_msys = {r[0]: r for r in table}
    kids = {}
    for r in table:
        kids.setdefault(r[1], []).append(r)
    frontier = [by_win[w][0] for w in list(procs) if w in by_win]
    seen = set(frontier)
    while frontier:
        mp = frontier.pop()
        for r in kids.get(mp, []):
            if r[0] in seen:
                continue
            seen.add(r[0])
            frontier.append(r[0])
            parent = by_msys.get(r[1])
            procs[r[3]] = (r[4].rsplit('/', 1)[-1], parent[3] if parent else None)
    return {pid: v for pid, v in procs.items() if not v[0].lower().startswith('conhost')}


def leaves_first(procs: dict) -> list[tuple[int, str]]:
    """[(winpid, name)] with leaf processes (no child inside the task) first."""
    parents = {v[1] for v in procs.values()}
    return sorted(((pid, v[0]) for pid, v in procs.items()), key=lambda kv: kv[0] in parents)


def signature(procs: dict) -> tuple:
    """行程集合的存活 pid、累計 CPU 秒數與 I/O 位元組,用來判斷是否靜止。"""
    cpu = io = 0.0
    alive = []
    for pid in procs:
        try:
            p = psutil.Process(pid)
            t = p.cpu_times()
            c = p.io_counters()
            cpu += t.user + t.system
            io += c.read_bytes + c.write_bytes + c.other_bytes
            alive.append(pid)
        except Exception:
            continue
    return (frozenset(alive), round(cpu, 3), io)


def output_state(path: str) -> tuple:
    """輸出檔的 (大小, 修改時間);讀不到回傳 (None, None)。"""
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime)
    except OSError:
        return (None, None)


# ---------------------------------------------------------------- watching

class Watch:
    def __init__(self, task, state_path, now):
        self.task = task
        self.state_path = state_path
        self.state = load_json(state_path, {'wakes': 0, 'last_wake_ts': 0})
        self.shell = None
        self.procs = {}
        self.last = None
        self.idle_since = now
        self.gone_samples = 0

    @property
    def wakes(self) -> int:
        """已經喚醒過的次數。"""
        return int(self.state.get('wakes', 0))

    def exhausted(self) -> bool:
        """喚醒次數是否已用完。"""
        # unmapped tasks wake at most once (design §D); otherwise a dead task left by a crash
        # would get a heartbeat every LIFETIME forever
        return self.wakes >= (MAX_WAKES if self.shell is not None else 1)

    def sample(self, root_pid: int | None, table_fn: Callable[[], list], now: float) -> str | None:
        """Update idle tracking. Returns 'gone' when the mapped processes have exited."""
        if self.shell is None:
            self.shell = map_shell(root_pid, self.task)
        out = output_state(self.task.output_path) if self.task.output_path else (None, None)
        if self.shell is not None:
            try:
                running = self.shell.is_running()
            except Exception:
                running = False
            self.procs = task_processes(self.shell, table_fn()) if running else {}
            sig = signature(self.procs) if self.procs else (frozenset(), 0, 0)
            if not sig[0]:
                self.gone_samples += 1
                if self.gone_samples >= 2:
                    return 'gone'
            else:
                self.gone_samples = 0
            cur = (sig, out)
        else:
            cur = (None, out)
        if cur != self.last:
            self.last = cur
            self.idle_since = now
        return None

    def due(self, now: float) -> bool:
        """是否已靜止夠久,該喚醒了。"""
        idle = now - self.idle_since
        if self.shell is None:
            return self.wakes == 0 and idle >= UNMAPPED_STALL
        return not self.exhausted() and idle >= STALL * (2 ** self.wakes)

    def record_wake(self, now: float) -> None:
        """記錄一次喚醒並存檔。"""
        self.state['wakes'] = self.wakes + 1
        self.state['last_wake_ts'] = now
        save_json(self.state_path, self.state)

    def describe(self, now: float) -> str:
        """組出喚醒訊息。"""
        t = self.task
        idle = int(now - self.idle_since)
        size = output_state(t.output_path)[0] if t.output_path else None
        head = ' '.join(t.command.split())[:120]
        lines = []
        if self.shell is None:
            lines.append(f'[bg-watch] 背景任務 {t.id} 疑似卡住:{idle} 秒沒有新輸出({size} bytes),'
                         f'找不到對應的行程,無法確認 CPU/I/O。')
        else:
            lines.append(f'[bg-watch] 背景任務 {t.id} 疑似卡住:{idle} 秒沒有新輸出({size} bytes),'
                         f'行程 CPU/I/O 全靜止。')
        lines.append(f'  指令開頭:{head}')
        if t.output_path:
            lines.append(f'  輸出檔:{t.output_path}')
        ordered = leaves_first(self.procs)
        if ordered:
            lines.append('  靜止中的行程(葉節點在前):' + '、'.join(f'{n}(WINPID {p})' for p, n in ordered[:8]))
        parents = {v[1] for v in self.procs.values()}
        leaf = next((p for p, n in ordered if p not in parents), None)
        kill_hint = f'taskkill //F //PID {leaf}' if leaf else 'taskkill //F //PID <卡住的葉節點 WINPID>'
        lines.append('  常見原因:指令含 `<<` 或空白後接 `<` 時,Bash 工具不接 </dev/null,讀 stdin 的指令會永遠等'
                     '(41-lessons L313/L315);msys 的 kill/timeout 殺不掉。')
        lines.append(f'  處置:不需要了 → TaskStop {t.id};要讓後續步驟繼續 → {kill_hint};修好指令再重跑。'
                     f'這是預期中的長等待就忽略(第 {self.wakes + 1}/{MAX_WAKES} 次提醒)。')
        return '\n'.join(lines)


def emit(text: str) -> None:
    """把訊息以 UTF-8 寫到 stderr。"""
    sys.stderr.buffer.write((text + '\n').encode('utf-8'))
    sys.stderr.buffer.flush()


def run(payload: dict, clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        table_fn: Callable[[], list] = msys_table) -> int:
    """監看主迴圈;回傳 hook 的結束碼(2 = 喚醒)。"""
    sid = str(payload.get('session_id') or '')
    tpath = payload.get('transcript_path')
    if not sid or not tpath or not os.path.exists(tpath):
        return 0
    safe = re.sub(r'[^\w.\-]', '_', sid)
    state_dir = os.environ.get('BGWATCH_STATE_DIR') or os.path.join(
        tempfile.gettempdir(), 'claude-bgwatch', safe)
    os.makedirs(state_dir, exist_ok=True)
    scanner = TranscriptScanner(tpath)
    scanner.scan()
    start = clock()
    watches, locks = {}, []
    for t in scanner.pending():
        lp = os.path.join(state_dir, t.id + '.lock')
        if acquire_lock(lp):
            locks.append(lp)
            watches[t.id] = Watch(t, os.path.join(state_dir, t.id + '.json'), start)
    if not watches:
        return 0
    log('watch_start', session=sid, tasks=list(watches))
    root = find_root_pid()
    try:
        while True:
            now = clock()
            scanner.scan()
            for tid in list(watches):
                if scanner.is_done(tid):
                    log('watch_done', session=sid, task=tid, how='notification')
                    del watches[tid]
            table_cache = []

            def table() -> list:
                """本輪共用的 msys 行程表(只查一次)。"""
                if not table_cache:
                    table_cache.append(table_fn())
                return table_cache[0]

            for tid, w in list(watches.items()):
                if w.sample(root, table, now) == 'gone':
                    log('watch_done', session=sid, task=tid, how='processes_gone')
                    del watches[tid]
            if not watches:
                return 0
            if all(w.exhausted() for w in watches.values()):
                log('watch_exhausted', session=sid, tasks=list(watches))
                return 0
            due = [w for w in watches.values() if w.due(now)]
            if due:
                msgs = []
                for w in due:
                    msgs.append(w.describe(now))
                    w.record_wake(now)
                    log('stall_wake', session=sid, task=w.task.id, wakes=w.wakes,
                        idle=int(now - w.idle_since), mapped=w.shell is not None,
                        procs=[v[0] for v in w.procs.values()])
                emit('\n'.join(msgs))
                return 2
            if now - start >= LIFETIME:
                live = [w for w in watches.values() if not w.exhausted()]
                if not live:
                    return 0
                ids = '、'.join(w.task.id for w in live)
                log('heartbeat', session=sid, tasks=[w.task.id for w in live])
                emit(f'[bg-watch] 心跳:背景任務 {ids} 已跑超過 {int(LIFETIME // 60)} 分鐘仍未結束。'
                     f'看一下輸出檔確認進度;回合結束時監看會自動重新掛上。')
                return 2
            sleep(INTERVAL)
    finally:
        for lp in locks:
            release_lock(lp)


def main() -> int:
    """hook 進入點;任何例外都回傳 0(fail-open)。"""
    try:
        raw = sys.stdin.buffer.read().decode('utf-8', errors='replace')
        if not raw.strip():
            return 0
        return run(json.loads(raw))
    except Exception as e:
        log('error', detail=repr(e)[:300])
        return 0


if __name__ == '__main__':
    sys.exit(main())
