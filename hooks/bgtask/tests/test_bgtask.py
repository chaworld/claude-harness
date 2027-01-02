"""Unit tests for stdin_guard.py (design §A) and bg_watch.py.

bg_watch covers design §B/§C (state machine with a fake clock).
Run: python -X utf8 -m pytest C:\\Users\\USER\\.claude\\hooks\\bgtask\\tests -q
"""
import json
import os
import subprocess
import sys

import psutil
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
FIX = os.path.join(HERE, 'fixtures')
sys.path.insert(0, PKG)
import bg_watch  # noqa: E402
import stdin_guard  # noqa: E402

PY = sys.executable
INCIDENT_TASK = 'bsf3wbbul'


def read_fixture_lines():
    with open(os.path.join(FIX, 'incident.jsonl'), encoding='utf-8') as f:
        return [line for line in f if line.strip()]


def incident_cmd():
    with open(os.path.join(FIX, 'incident_cmd.txt'), encoding='utf-8') as f:
        return f.read()


# ====================================================================== §A stdin_guard

POSITIVES = [
    ('cat > a.py; cat > b.py <<\'EOF\'\nx\nEOF', 'cat'),
    ('timeout 5 cat; echo hi <<E\nE', 'cat'),
    ('python3 -X utf8; cat <<E\nbody\nE', 'python3'),
    ('node - ; cat <<E\nE', 'node'),
    ('F=1 cat > x; true <<E\nE', 'cat'),
    ('if true; then cat; fi; cat <<E\nE', 'cat'),
    ('echo $(cat) <<E\nE', 'cat'),
    ('cat  # see <<EOF', 'cat'),
    ('cat - > out.txt; echo <<E\nE', 'cat'),
    ('/usr/bin/tac > r.txt; x <<E\nE', 'tac'),
    ('py; echo <<E\nE', 'py'),
    ('python.exe -X utf8 -W ignore; echo <<E\nE', 'python'),
]

NEGATIVES = [
    'git commit -m "$(cat <<\'EOF\'\nmsg line\nEOF\n)"',
    "python -X utf8 - <<'EOF'\nprint(1)\nEOF",
    'ls | cat; echo <<E\nE',
    "python --version; cat <<'E'\nx\nE",
    'cat a.txt <<<x',
    'cat $F <<x\ny\nx',
    'cat "${F}" > out; echo <<E\nE',
    'python script.py; cat <<E\nE',
    'python -c "print(1)"; cat <<E\nE',
    'python -m pytest -q; cat <<E\nE',
    'cat < in.txt',
    'cat',                              # keeps </dev/null: no `<<` / ` <`
    'python3',                          # same
    'cat file.txt 2>/dev/null; x <<E\nE',
    'cat <<E\nunterminated heredoc swallows the rest\ncat',
    "echo 'unbalanced <<E",             # shlex ValueError -> allow
    'cmd | while read x; do echo $x; done <<E\nE',
    'node app.js; cat <<E\nE',
    'a<b',                              # no whitespace before `<`: keeps </dev/null
]


def test_incident_command_is_denied():
    hits = stdin_guard.find_orphans(incident_cmd())
    assert [h[0] for h in hits] == ['cat']
    assert 'chk.py' in hits[0][1]


@pytest.mark.parametrize('cmd,reader', POSITIVES)
def test_positive(cmd, reader):
    hits = stdin_guard.find_orphans(cmd)
    assert hits, cmd
    assert hits[0][0] == reader


@pytest.mark.parametrize('cmd', NEGATIVES)
def test_negative(cmd):
    assert stdin_guard.find_orphans(cmd) == [], cmd


def test_heredoc_body_is_not_parsed():
    cmd = "python - <<'EOF'\ncat\npython\nEOF\necho done"
    assert stdin_guard.find_orphans(cmd) == []


def test_dash_heredoc_with_tab_terminator():
    cmd = 'cat <<-EOF\n\tcat\n\tEOF\necho ok'
    assert stdin_guard.find_orphans(cmd) == []


def run_guard(payload, tmp_path):
    env = dict(os.environ, BGWATCH_LOG=str(tmp_path / 'g.jsonl'))
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode('utf-8')
    return subprocess.run([PY, '-X', 'utf8', os.path.join(PKG, 'stdin_guard.py')], input=data,
                          capture_output=True, env=env, timeout=30)


def test_guard_main_denies_with_exit_2(tmp_path):
    r = run_guard({'session_id': 's', 'tool_name': 'Bash',
                   'tool_input': {'command': incident_cmd()}}, tmp_path)
    assert r.returncode == 2
    err = r.stderr.decode('utf-8')
    assert '[stdin-guard]' in err and 'L313' in err and 'chk.py' in err
    rec = json.loads((tmp_path / 'g.jsonl').read_text(encoding='utf-8').splitlines()[-1])
    assert rec['event'] == 'guard_deny' and rec['session'] == 's'


@pytest.mark.parametrize('payload', [
    {'tool_name': 'Bash', 'tool_input': {'command': 'ls -la'}},
    {'tool_name': 'PowerShell', 'tool_input': {'command': 'cat; x <<E'}},
    {'tool_name': 'Bash', 'tool_input': {}},
    b'',
    b'not json',
])
def test_guard_main_allows(payload, tmp_path):
    assert run_guard(payload, tmp_path).returncode == 0


def test_guard_fast_path_keeps_json_escaped_operator(tmp_path):
    """`<` written as \\u003c in the JSON must still be checked, not skipped by the fast path."""
    raw = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': incident_cmd()}})
    assert run_guard(raw.replace('<', '\\u003c').encode('ascii'), tmp_path).returncode == 2


# ====================================================================== §B transcript

def write_transcript(path, lines):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.writelines(lines)


def test_scanner_finds_incident_task_then_done(tmp_path):
    lines = read_fixture_lines()
    tp = tmp_path / 't.jsonl'
    write_transcript(tp, lines[:2])
    sc = bg_watch.TranscriptScanner(str(tp))
    sc.scan()
    [t] = sc.pending()
    assert t.id == INCIDENT_TASK and t.tool == 'Bash'
    assert t.command.startswith('cat > "$TEMP/../chk.py"')
    assert t.output_path.endswith(INCIDENT_TASK + '.output')
    assert t.tool_use_id == 'toolu_01BmXhnWwosWV4TzmfcVrJLp'
    with open(tp, 'a', encoding='utf-8', newline='\n') as f:
        f.write(lines[2])
    sc.scan()
    assert sc.pending() == []


def test_scanner_incremental_partial_line(tmp_path):
    lines = read_fixture_lines()
    tp = tmp_path / 't.jsonl'
    write_transcript(tp, lines[:1])
    sc = bg_watch.TranscriptScanner(str(tp))
    sc.scan()
    half = len(lines[1]) // 2
    with open(tp, 'a', encoding='utf-8', newline='\n') as f:
        f.write(lines[1][:half])
    sc.scan()
    assert sc.pending() == []
    with open(tp, 'a', encoding='utf-8', newline='\n') as f:
        f.write(lines[1][half:])
    sc.scan()
    assert [t.id for t in sc.pending()] == [INCIDENT_TASK]


def test_scanner_taskstop_marks_done(tmp_path):
    lines = read_fixture_lines()[:2]
    stop = {'type': 'assistant', 'timestamp': '2026-12-01T13:00:00Z',
            'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 'toolu_x', 'name': 'TaskStop',
                 'input': {'task_id': INCIDENT_TASK}}]}}
    tp = tmp_path / 't.jsonl'
    write_transcript(tp, lines + [json.dumps(stop) + '\n'])
    sc = bg_watch.TranscriptScanner(str(tp))
    sc.scan()
    assert sc.pending() == []


def test_scanner_ignores_task_tag_quoted_by_assistant(tmp_path):
    lines = read_fixture_lines()[:2]
    quote = {'type': 'assistant', 'timestamp': '2026-12-01T13:00:00Z',
             'message': {'role': 'assistant', 'content': [
                 {'type': 'tool_use', 'id': 'toolu_y', 'name': 'Bash',
                  'input': {'command': f'echo "<task-id>{INCIDENT_TASK}</task-id>"'}}]}}
    tp = tmp_path / 't.jsonl'
    write_transcript(tp, lines + [json.dumps(quote) + '\n'])
    sc = bg_watch.TranscriptScanner(str(tp))
    sc.scan()
    assert [t.id for t in sc.pending()] == [INCIDENT_TASK]


# ============================================================ §C state machine (fake clock)

class FakeShell:
    pid = 50

    def is_running(self):
        return True


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Pending incident task in a temp transcript.

    Isolated state dir / log, fake clock, no real processes.
    """
    tp = tmp_path / 't.jsonl'
    write_transcript(tp, read_fixture_lines()[:2])
    state = tmp_path / 'state'
    monkeypatch.setenv('BGWATCH_STATE_DIR', str(state))
    monkeypatch.setattr(bg_watch, 'LOG_PATH', str(tmp_path / 'bg.jsonl'))
    monkeypatch.setattr(bg_watch, 'STALL', 100.0)
    monkeypatch.setattr(bg_watch, 'UNMAPPED_STALL', 500.0)
    monkeypatch.setattr(bg_watch, 'INTERVAL', 5.0)
    monkeypatch.setattr(bg_watch, 'LIFETIME', 10_000.0)
    monkeypatch.setattr(bg_watch, 'find_root_pid', lambda: 1)
    emitted = []
    monkeypatch.setattr(bg_watch, 'emit', emitted.append)

    class Env:
        pass

    e = Env()
    e.tp, e.state, e.emitted, e.clock = tp, state, emitted, Clock()
    e.payload = {'session_id': 'sess', 'transcript_path': str(tp)}
    e.log = lambda: [json.loads(x) for x in
                     (tmp_path / 'bg.jsonl').read_text(encoding='utf-8').splitlines()]

    def run(**kw):
        return bg_watch.run(e.payload, clock=e.clock, sleep=e.clock.sleep,
                            table_fn=lambda: [], **kw)

    e.run = run
    e.start = e.clock.t
    return e


def mapped(monkeypatch, procs_seq=None, sig_seq=None):
    """Patch process discovery.

    A fake shell whose processes/signatures come from the given callables.
    """
    monkeypatch.setattr(bg_watch, 'map_shell', lambda root, task: FakeShell())
    procs = {100: ('cat', 50), 50: ('bash.exe', None)}
    monkeypatch.setattr(bg_watch, 'task_processes', procs_seq or (lambda shell, table: procs))
    monkeypatch.setattr(bg_watch, 'signature', sig_seq or (lambda p: (frozenset(p), 1.0, 10)))


def state_of(e):
    return json.loads((e.state / (INCIDENT_TASK + '.json')).read_text(encoding='utf-8'))


def test_mapped_stall_wakes_after_stall_with_leaf_kill_hint(env, monkeypatch):
    mapped(monkeypatch)
    assert env.run() == 2
    assert 100 <= env.clock.t - env.start <= 105
    msg = env.emitted[-1]
    assert (INCIDENT_TASK in msg and 'taskkill //F //PID 100' in msg
            and 'TaskStop ' + INCIDENT_TASK in msg)
    assert '第 1/3 次提醒' in msg
    assert state_of(env)['wakes'] == 1
    assert not (env.state / (INCIDENT_TASK + '.lock')).exists()
    assert env.log()[-1]['event'] == 'stall_wake'


def test_backoff_doubles_then_exhausts(env, monkeypatch):
    mapped(monkeypatch)
    gaps = []
    for _ in range(3):
        t0 = env.clock.t
        assert env.run() == 2
        gaps.append(env.clock.t - t0)
    assert [round(g, -1) for g in gaps] == [100, 200, 400]
    assert '第 3/3 次提醒' in env.emitted[-1]
    t0 = env.clock.t
    assert env.run() == 0                       # exhausted: exit at once, no wake
    assert env.clock.t - t0 < 10
    assert env.log()[-1]['event'] == 'watch_exhausted'


def test_activity_resets_idle_timer(env, monkeypatch):
    calls = {'n': 0}

    def sig(p):
        calls['n'] += 1
        # CPU grows for 20 samples (~100 s), then stops
        return (frozenset(p), float(min(calls['n'], 20)), 10)

    mapped(monkeypatch, sig_seq=sig)
    assert env.run() == 2
    assert env.clock.t - env.start >= 195


def test_output_growth_counts_as_activity(env, monkeypatch):
    monkeypatch.setattr(bg_watch, 'map_shell', lambda root, task: None)
    grow = {'n': 0}

    def fake_output_state(path):
        grow['n'] += 1
        return (min(grow['n'], 40), 0)           # output grows for 40 samples (~200 s), then stops

    monkeypatch.setattr(bg_watch, 'output_state', fake_output_state)
    assert env.run() == 2                        # unmapped: 500 s after the last growth
    assert env.clock.t - env.start >= 690


def test_unmapped_wakes_once_then_stops(env, monkeypatch):
    monkeypatch.setattr(bg_watch, 'map_shell', lambda root, task: None)
    assert env.run() == 2
    assert 500 <= env.clock.t - env.start <= 505
    assert '找不到對應的行程' in env.emitted[-1]
    t0 = env.clock.t
    # second watcher: unmapped + 1 wake = exhausted, no heartbeat loop
    assert env.run() == 0
    assert env.clock.t - t0 < 10
    assert len(env.emitted) == 1
    assert state_of(env)['wakes'] == 1


def test_heartbeat_for_busy_mapped_task_does_not_count_as_wake(env, monkeypatch):
    calls = {'n': 0}

    def sig(p):
        calls['n'] += 1
        return (frozenset(p), float(calls['n']), 10)  # CPU keeps moving: never stalls

    mapped(monkeypatch, sig_seq=sig)
    assert env.run() == 2
    assert env.clock.t - env.start >= 10_000
    assert '心跳' in env.emitted[-1]
    assert not (env.state / (INCIDENT_TASK + '.json')).exists()   # no wake recorded


def test_processes_gone_exits_quietly(env, monkeypatch):
    mapped(monkeypatch, procs_seq=lambda shell, table: {})
    assert env.run() == 0
    assert env.emitted == []
    assert env.log()[-1] == {**env.log()[-1], 'event': 'watch_done', 'how': 'processes_gone'}


def test_notification_mid_watch_exits_quietly(env, monkeypatch):
    mapped(monkeypatch)
    notif = read_fixture_lines()[2]
    real_sleep = env.clock.sleep

    def sleep_then_notify(s):
        real_sleep(s)
        if env.clock.t - env.start >= 30:
            with open(env.tp, 'a', encoding='utf-8', newline='\n') as f:
                f.write(notif)

    rc = bg_watch.run(env.payload, clock=env.clock, sleep=sleep_then_notify, table_fn=lambda: [])
    assert rc == 0 and env.emitted == []
    assert env.log()[-1]['how'] == 'notification'


def test_live_lock_blocks_second_watcher(env, monkeypatch):
    mapped(monkeypatch)
    env.state.mkdir(parents=True, exist_ok=True)
    me = psutil.Process()
    (env.state / (INCIDENT_TASK + '.lock')).write_text(
        json.dumps({'pid': me.pid, 'create_time': me.create_time()}), encoding='utf-8')
    t0 = env.clock.t
    assert env.run() == 0
    assert env.clock.t == t0                     # returned before sampling


def test_stale_lock_is_taken_over(env, monkeypatch):
    mapped(monkeypatch)
    env.state.mkdir(parents=True, exist_ok=True)
    me = psutil.Process()
    (env.state / (INCIDENT_TASK + '.lock')).write_text(
        json.dumps({'pid': me.pid, 'create_time': me.create_time() - 999}),
        encoding='utf-8')  # PID reused
    assert env.run() == 2


def test_no_pending_tasks_returns_immediately(env):
    with open(env.tp, 'a', encoding='utf-8', newline='\n') as f:
        f.write(read_fixture_lines()[2])
    assert env.run() == 0


PS_W_SAMPLE = (
    '      PID    PPID    PGID     WINPID   TTY         UID    STIME COMMAND\n'
    '    65540       0       0          4  ?              0   Nov 30 System\n'
    '       89       1      89      28792  ?         197609 13:05:19 /usr/bin/bash\n'
    'I      92      89      89      25692  ?         197609 13:05:19 /usr/bin/timeout\n'
    '      120      92      89      30748  ?         197609   Dec  1 /usr/bin/cat\n'
    '    65800       0       0      12000  ?         197609 13:05:19 '
    'C:\\Windows\\System32\\cmd.exe\n'
)


def test_msys_table_argv_and_parsing(monkeypatch):
    calls = []

    class Done:
        stdout = PS_W_SAMPLE.encode('utf-8')

    def fake_run(argv, **kw):
        calls.append((argv, kw))
        return Done()

    monkeypatch.setattr(bg_watch.os.path, 'exists', lambda p: True)
    monkeypatch.setattr(bg_watch.subprocess, 'run', fake_run)
    rows = bg_watch.msys_table()
    [(argv, kw)] = calls
    assert argv == [r'C:\Program Files\Git\usr\bin\ps.exe', '-W']
    assert kw['creationflags'] == 0x08000000
    assert (kw['stdin'] == subprocess.DEVNULL and kw['capture_output'] is True
            and kw['timeout'] == 15)
    assert rows == [(89, 1, 89, 28792, '/usr/bin/bash'), (92, 89, 89, 25692, '/usr/bin/timeout'),
                    (120, 92, 89, 30748, '/usr/bin/cat')]
    # `Dec  1` STIME keeps the row; non-msys rows dropped


def test_leaves_first_orders_leaf_before_parents():
    procs = {50: ('bash.exe', None), 60: ('timeout', 50), 100: ('cat', 60)}
    assert bg_watch.leaves_first(procs)[0] == (100, 'cat')


@pytest.mark.parametrize('stdin', [
    b'', b'not json', b'{"session_id": "x", "transcript_path": "Z:/nope.jsonl"}'])
def test_watch_main_fails_open(stdin, tmp_path):
    env = dict(os.environ, BGWATCH_LOG=str(tmp_path / 'bg.jsonl'),
               BGWATCH_STATE_DIR=str(tmp_path / 's'))
    r = subprocess.run([PY, '-X', 'utf8', os.path.join(PKG, 'bg_watch.py')], input=stdin,
                       capture_output=True, env=env, timeout=60)
    assert r.returncode == 0
