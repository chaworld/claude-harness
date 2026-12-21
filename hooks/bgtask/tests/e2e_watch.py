"""End-to-end check of bg_watch.py against real Git-bash process trees (design verification plan).

Usage: python -X utf8 e2e_watch.py        (takes ~2 minutes; exit 0 = all cases passed)
This script plays the role of claude.exe: shells are its direct children (BGWATCH_ROOT_PID = this
pid), stdin is a pipe that is never closed (same as the Bash tool when </dev/null is dropped),
stdout goes to <task>.output.
Cases:
  A  busy CPU loop (no output, ~40 s) + short task (sleep 8)
     -> watcher exits 0 with no wake (processes_gone)
  B  `timeout 600 cat` stuck on stdin -> exit 2 within STALL + slack; kill hint names the cat leaf;
     taskkill on that leaf lets the shell continue and finish
  C  conhost / OpenConsole count does not grow while the watcher samples `ps -W`
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
WATCH = os.path.join(os.path.dirname(HERE), 'bg_watch.py')
GIT_BASH = r'C:\Program Files\Git\bin\bash.exe'
CREATE_NO_WINDOW = 0x08000000
STALL, INTERVAL = 20, 3
FAILS = []


def check(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond:
        FAILS.append(what)


def console_count():
    n = 0
    for p in psutil.process_iter(['name']):
        if (p.info['name'] or '').lower() in ('conhost.exe', 'openconsole.exe'):
            n += 1
    return n


def start_task(work, task_id, command):
    out = os.path.join(work, task_id + '.output')
    fh = open(out, 'wb')
    proc = subprocess.Popen([GIT_BASH, '-c', command], stdin=subprocess.PIPE, stdout=fh,
                            stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
    return proc, out, fh


def transcript_lines(task_id, tool_use_id, command, out):
    ts = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())
    use = {'type': 'assistant', 'timestamp': ts, 'message': {'role': 'assistant', 'content': [
        {'type': 'tool_use', 'id': tool_use_id, 'name': 'Bash', 'input': {'command': command}}]}}
    res = {'type': 'user', 'timestamp': ts, 'message': {'role': 'user', 'content': [
        {'tool_use_id': tool_use_id, 'type': 'tool_result',
         'content': (f'Command running in background with ID: {task_id}. '
                     f'Output is being written to: {out}')}]},
        'toolUseResult': {'stdout': '', 'stderr': '', 'backgroundTaskId': task_id}}
    return [json.dumps(use) + '\n', json.dumps(res) + '\n']


def run_watch(work, name, tasks):
    tp = os.path.join(work, name + '.jsonl')
    with open(tp, 'w', encoding='utf-8', newline='\n') as f:
        for t in tasks:
            f.writelines(transcript_lines(*t))
    env = dict(os.environ, BGWATCH_ROOT_PID=str(os.getpid()), BGWATCH_STALL_SEC=str(STALL),
               BGWATCH_INTERVAL_SEC=str(INTERVAL), BGWATCH_LIFETIME_SEC='300',
               BGWATCH_STATE_DIR=os.path.join(work, name + '-state'),
               BGWATCH_LOG=os.path.join(work, name + '.log'))
    payload = json.dumps({'session_id': 'e2e-' + name, 'transcript_path': tp}).encode('utf-8')
    t0 = time.time()
    r = subprocess.run([sys.executable, '-X', 'utf8', WATCH], input=payload, capture_output=True,
                       env=env, timeout=400, creationflags=CREATE_NO_WINDOW)
    log = []
    if os.path.exists(env['BGWATCH_LOG']):
        with open(env['BGWATCH_LOG'], encoding='utf-8') as f:
            log = [json.loads(x) for x in f if x.strip()]
    return r.returncode, r.stderr.decode('utf-8', errors='replace'), time.time() - t0, log


def case_a(work):
    busy_cmd = 'end=$((SECONDS+40)); while [ $SECONDS -lt $end ]; do :; done; echo busy-done'
    short_cmd = 'sleep 8; echo e2e-short-done'
    pa, oa, fa = start_task(work, 'e2ebusy1', busy_cmd)
    pb, ob, fb = start_task(work, 'e2eshort', short_cmd)
    try:
        time.sleep(2)
        rc, err, dt, log = run_watch(work, 'a', [('e2ebusy1', 'toolu_a1', busy_cmd, oa),
                                                  ('e2eshort', 'toolu_a2', short_cmd, ob)])
        print(f'   A: rc={rc} dt={dt:.0f}s '
              f'log={[e["event"] + ":" + str(e.get("how", "")) for e in log]}')
        check(rc == 0 and not err.strip(), 'A busy + short task: no wake, exit 0')
        done = {e['task']: e.get('how') for e in log if e['event'] == 'watch_done'}
        check(done == {'e2ebusy1': 'processes_gone', 'e2eshort': 'processes_gone'},
              'A both tasks ended as processes_gone')
        check(dt >= 38,
              'A watcher stayed until the busy loop finished (CPU activity kept it from waking)')
    finally:
        for p, fh in ((pa, fa), (pb, fb)):
            if p.poll() is None:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(p.pid)], capture_output=True)
            fh.close()


def case_b(work):
    cmd = 'echo before; timeout 600 cat; echo after-kill'
    p, out, fh = start_task(work, 'e2estuck', cmd)
    try:
        time.sleep(2)
        rc, err, dt, log = run_watch(work, 'b', [('e2estuck', 'toolu_b1', cmd, out)])
        print(f'   B: rc={rc} dt={dt:.0f}s')
        print('   ' + err.strip().replace('\n', '\n   '))
        check(rc == 2, 'B stuck task: exit 2 (wake)')
        check(STALL <= dt <= STALL + 6 * INTERVAL + 10, f'B woke within STALL+slack ({dt:.0f}s)')
        m = re.search(r'taskkill //F //PID (\d+)', err)
        leaf = int(m.group(1)) if m else None
        leaf_name = (psutil.Process(leaf).name().lower()
                     if leaf and psutil.pid_exists(leaf) else None)
        check(leaf_name == 'cat.exe', f'B kill hint names the cat leaf (got {leaf_name})')
        check('e2estuck' in err and '第 1/3 次提醒' in err,
              'B message names the task and the wake count')
        if leaf:
            subprocess.run(['taskkill', '/F', '/PID', str(leaf)], capture_output=True)
        try:
            p.wait(timeout=30)
            finished = True
        except subprocess.TimeoutExpired:
            finished = False
        fh.flush()
        with open(out, 'rb') as f:
            text = f.read().decode('utf-8', errors='replace')
        check(finished and 'after-kill' in text,
              'B killing the leaf lets the shell continue and exit')
        st = os.path.join(work, 'b-state')
        check(not any(n.endswith('.lock') for n in os.listdir(st)), 'B lock released')
    finally:
        if p.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(p.pid)], capture_output=True)
        fh.close()


def main():
    work = tempfile.mkdtemp(prefix='bgwatch-e2e-')
    print('work dir', work)
    before = console_count()
    case_a(work)
    case_b(work)
    after = console_count()
    check(after <= before, f'C console host count did not grow ({before} -> {after})')
    print('RESULT', 'ALL PASS' if not FAILS else f'{len(FAILS)} FAIL')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    sys.exit(main())
