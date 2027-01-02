"""done_gate.py 的測試:九類行為案例,加上與 quality-gate.ps1、loop_telemetry 的兩組對照。

全部用 tmp_path:hook 以複本執行(複本旁的 done_gate.json 與 logs 都在暫存目錄),
熔斷計數檔靠把 TEMP 指到暫存目錄隔離,不碰正本的 mode 與 log。
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parent.parent
CLAUDE_ROOT = HOOKS_DIR.parent
sys.path.insert(0, str(HOOKS_DIR))
import done_gate  # noqa: E402

GATE_PS1 = CLAUDE_ROOT / 'scripts' / 'quality-gate.ps1'
TELEMETRY_PY = CLAUDE_ROOT / 'scripts' / 'health' / 'loop_telemetry.py'
TS = '2026-12-03T01:00:00.000Z'


# ---------- 夾具產生器(格式照真實 transcript:緊湊 JSON,一行一筆) ----------

def user_line(content: object, ts: str | None = TS, **extra: object) -> dict:
    """真使用者(或注入)訊息行。"""
    obj: dict = {'parentUuid': None, 'isSidechain': False, 'type': 'user',
                 'message': {'role': 'user', 'content': content}, 'sessionId': 's1'}
    if ts is not None:
        obj['timestamp'] = ts
    obj.update(extra)
    return obj


def tool_use(name: str, **tool_input: object) -> dict:
    """assistant 內容裡的 tool_use 區塊。"""
    return {'type': 'tool_use', 'id': 'toolu_x', 'name': name, 'input': tool_input}


def assistant_line(*blocks: dict, sidechain: bool = False) -> dict:
    """assistant 行(含一個以上 tool_use 區塊)。"""
    return {'parentUuid': None, 'isSidechain': sidechain, 'type': 'assistant',
            'message': {'role': 'assistant', 'content': list(blocks)},
            'timestamp': TS, 'sessionId': 's1'}


def result_line() -> dict:
    """tool_result 行(使用者角色,內容是 tool_result 區塊)。"""
    return user_line([{'tool_use_id': 'toolu_x', 'type': 'tool_result', 'content': 'ok'}],
                     toolUseResult={'stdout': 'ok'})


def write_jsonl(path: Path, lines: list[dict]) -> Path:
    """把夾具寫成緊湊 JSONL。"""
    with open(path, 'w', encoding='utf-8', newline='\n') as handle:
        for obj in lines:
            handle.write(json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n')
    return path


def make_contract(root: Path, entries: dict) -> None:
    """在 root 建 .claude\\quality.json。"""
    (root / '.claude').mkdir(parents=True, exist_ok=True)
    (root / '.claude' / 'quality.json').write_text(json.dumps(entries), encoding='utf-8')


class Hook:
    """在暫存目錄裡以 done_gate.py 複本執行 Stop hook。"""

    def __init__(self, base: Path, mode: str = 'block') -> None:
        self.base = base
        self.hooks = base / 'claude' / 'hooks'
        self.hooks.mkdir(parents=True)
        shutil.copy2(HOOKS_DIR / 'done_gate.py', self.hooks / 'done_gate.py')
        (self.hooks / 'done_gate.json').write_text(json.dumps({'mode': mode}), encoding='utf-8')
        self.temp = base / 'temp'
        self.temp.mkdir()
        self.log = base / 'claude' / 'logs' / 'done-gate.log'

    def run(self, payload: object, raw: bytes | None = None) -> subprocess.CompletedProcess:
        """餵 Stop 事件(或原始位元組)給 hook。"""
        data = raw if raw is not None else json.dumps(payload).encode('utf-8')
        env = dict(os.environ, TEMP=str(self.temp), TMP=str(self.temp))
        return subprocess.run([sys.executable, '-X', 'utf8', str(self.hooks / 'done_gate.py')],
                              input=data, capture_output=True, env=env, timeout=30)

    def counter(self, session_id: str) -> int | None:
        """讀熔斷計數;沒有檔回 None。"""
        path = self.temp / 'claude-done-gate' / (session_id + '.json')
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding='utf-8'))['blocks']


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    """有契約的專案:src 底下的 .py 有專屬測試。"""
    root = tmp_path / 'proj'
    (root / 'src').mkdir(parents=True)
    make_contract(root, {'語法': 'pwsh -NoProfile -Command "exit 0"',
                         '單元測試': {'command': 'pytest', 'when': ['src/*.py']}})
    return root


@pytest.fixture
def hook(tmp_path: Path) -> Hook:
    """block 模式的 hook。"""
    return Hook(tmp_path)


def stop_event(transcript: Path, session_id: str = 'sess1', **extra: object) -> dict:
    """組 Stop 事件。"""
    return dict({'hook_event_name': 'Stop', 'transcript_path': str(transcript),
                 'session_id': session_id, 'stop_hook_active': False, 'cwd': 'C:\\work'}, **extra)


def edit_turn(proj: Path, *later: dict, name: str = 'Edit', rel: str = 'src/a.py') -> list[dict]:
    """一個回合:使用者訊息、改檔、(之後的呼叫)。"""
    key = 'notebook_path' if name == 'NotebookEdit' else 'file_path'
    return [user_line('please change it'),
            assistant_line(tool_use(name, **{key: str(proj / rel)})),
            result_line(), *later]


def gate_call(tool: str = 'PowerShell') -> dict:
    """跑關卡的指令呼叫。"""
    return assistant_line(tool_use(tool, command=f'pwsh -NoProfile -File {GATE_PS1} -Root x'))


# ---------- 九類行為案例 ----------

def test_block_when_matched_file_not_gated(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """符合 when 的檔改了、沒跑關卡 -> block,reason 含檔、契約根、關卡指令。"""
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj))
    res = hook.run(stop_event(t))
    assert res.returncode == 0
    out = json.loads(res.stdout.decode('utf-8'))
    assert out['decision'] == 'block'
    target = str(proj / 'src' / 'a.py')
    assert target in out['reason']
    assert '-Root ' + str(proj) in out['reason']
    assert 'quality-gate.ps1' in out['reason'] and '-Changed ' + target in out['reason']
    assert out['reason'].startswith('本回合改了有專屬測試的檔(')
    assert hook.counter('sess1') == 1


@pytest.mark.parametrize('tool', ['PowerShell', 'Bash'])
def test_pass_when_gate_ran_after_edit(proj: Path, hook: Hook, tmp_path: Path, tool: str) -> None:
    """改檔之後跑了 quality-gate.ps1(Bash 或 PowerShell)-> 放行。"""
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj, gate_call(tool), result_line()))
    res = hook.run(stop_event(t))
    assert res.returncode == 0 and res.stdout == b''


def test_gate_mark_is_case_insensitive(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """指令裡的 QUALITY-GATE.PS1 大小寫不同也算跑過。"""
    call = assistant_line(tool_use('Bash', command='pwsh -File X:\\SCRIPTS\\QUALITY-GATE.PS1'))
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj, call))
    assert hook.run(stop_event(t)).stdout == b''


def test_block_when_edit_after_gate(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """先跑關卡、之後又改了有專屬測試的檔 -> block。"""
    lines = [user_line('go'), gate_call(), result_line(),
             assistant_line(tool_use('Edit', file_path=str(proj / 'src' / 'b.py'))),
             result_line()]
    t = write_jsonl(tmp_path / 't.jsonl', lines)
    out = json.loads(hook.run(stop_event(t)).stdout.decode('utf-8'))
    assert out['decision'] == 'block' and 'b.py' in out['reason']


def test_pass_when_file_not_matching_when(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """改的檔不符合任何 when(有契約但沒有專屬測試)-> 放行。"""
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj, rel='notes.md'))
    res = hook.run(stop_event(t))
    assert res.returncode == 0 and res.stdout == b''


def test_pass_when_no_contract(hook: Hook, tmp_path: Path) -> None:
    """往上找不到 .claude\\quality.json -> 放行。"""
    lone = tmp_path / 'lone'
    lone.mkdir()
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(lone, rel='src/a.py'))
    res = hook.run(stop_event(t))
    assert res.returncode == 0 and res.stdout == b''


def test_circuit_breaker_third_time_passes(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """連續違規:前兩次 block,第三次放行,計數停在 2。"""
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj))
    outs = [hook.run(stop_event(t, stop_hook_active=i > 0)).stdout for i in range(3)]
    assert json.loads(outs[0])['decision'] == 'block'
    assert json.loads(outs[1])['decision'] == 'block'
    assert outs[2] == b''
    assert hook.counter('sess1') == done_gate.MAX_BLOCKS


def test_circuit_breaker_is_per_session(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """不同 session_id 的計數互不影響。"""
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj))
    for _ in range(3):
        hook.run(stop_event(t, session_id='A'))
    assert json.loads(hook.run(stop_event(t, session_id='B')).stdout)['decision'] == 'block'


def test_log_mode_writes_log_without_decision(proj: Path, tmp_path: Path) -> None:
    """mode=log:stdout 空、log 多一行 WOULD-BLOCK,不建熔斷計數。"""
    h = Hook(tmp_path / 'logcase', mode='log')
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj))
    res = h.run(stop_event(t, session_id='sessL'))
    assert res.returncode == 0 and res.stdout == b''
    rows = h.log.read_text(encoding='utf-8').splitlines()
    assert len(rows) == 1
    fields = rows[0].split('\t')
    assert fields[1] == 'sessL' and fields[2] == 'WOULD-BLOCK'
    assert str(proj / 'src' / 'a.py') in fields[3]
    assert h.counter('sessL') is None


@pytest.mark.parametrize('mode_text', ['{"mode":"BLOCK"}', '{"mode":"x"}', '{not json', ''])
def test_unrecognized_mode_falls_back_to_log(proj: Path, tmp_path: Path, mode_text: str) -> None:
    """設定檔壞掉或值不認得 -> 當 log:不輸出 decision。"""
    h = Hook(tmp_path / 'm', mode='block')
    (h.hooks / 'done_gate.json').write_text(mode_text, encoding='utf-8')
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj))
    res = h.run(stop_event(t))
    assert res.returncode == 0 and res.stdout == b''
    assert h.log.exists()


def test_bad_inputs_fail_open(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """空 stdin、壞 JSON、非物件、transcript 缺或壞 -> exit 0 且不輸出。"""
    garbage = tmp_path / 'garbage.jsonl'
    garbage.write_bytes(b'\xff\xfe not json\n{"type":"user"\n\x00\x00\n')
    cases = [hook.run(None, raw=b''), hook.run(None, raw=b'{bad'), hook.run(None, raw=b'[1,2]'),
             hook.run(stop_event(tmp_path / 'missing.jsonl')),
             hook.run(stop_event(garbage)),
             hook.run({'session_id': 's'}),
             hook.run({'transcript_path': 123, 'session_id': 's'})]
    for res in cases:
        assert res.returncode == 0 and res.stdout == b''


@pytest.mark.parametrize('cwd', ['C:\\x\\eval-cwd\\a', 'D:\\bench-runs\\1',
                                 'C:\\Users\\U\\AppData\\Local\\Temp\\-scratchpad-z'])
def test_isolated_cwd_exempt(proj: Path, hook: Hook, tmp_path: Path, cwd: str) -> None:
    """cwd 符合 eval-cwd|bench-runs|-scratchpad- -> 放行(即使違規)。"""
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj))
    assert hook.run(stop_event(t, cwd=cwd)).stdout == b''


# ---------- 其他邊界 ----------

def test_edit_in_earlier_turn_is_ignored(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """上一回合改的檔不算;本回合只有讀檔 -> 放行。"""
    lines = edit_turn(proj) + [user_line('next question'),
                               assistant_line(tool_use('Read', file_path='x')), result_line()]
    t = write_jsonl(tmp_path / 't.jsonl', lines)
    assert hook.run(stop_event(t)).stdout == b''


def test_sidechain_edits_are_ignored(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """標了 isSidechain 的 assistant 工具呼叫不算本回合。"""
    lines = [user_line('go'),
             assistant_line(tool_use('Edit', file_path=str(proj / 'src' / 'a.py')),
                            sidechain=True)]
    t = write_jsonl(tmp_path / 't.jsonl', lines)
    assert hook.run(stop_event(t)).stdout == b''


def test_notebook_edit_uses_notebook_path(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """NotebookEdit 取 notebook_path。"""
    make_contract(proj, {'nb': {'command': 'x', 'when': ['nb/*.ipynb']}})
    t = write_jsonl(tmp_path / 't.jsonl', edit_turn(proj, name='NotebookEdit', rel='nb/n.ipynb'))
    out = json.loads(hook.run(stop_event(t)).stdout.decode('utf-8'))
    assert 'n.ipynb' in out['reason']


def test_file_list_capped_at_five(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """改了 7 個檔:檔清單只列 5 個,其餘寫「等 2 個」。"""
    calls = [assistant_line(tool_use('Write', file_path=str(proj / 'src' / f'f{i}.py')))
             for i in range(7)]
    t = write_jsonl(tmp_path / 't.jsonl', [user_line('go')] + calls)
    reason = json.loads(hook.run(stop_event(t)).stdout.decode('utf-8'))['reason']
    shown = reason.split('(', 1)[1].split(')', 1)[0]
    assert shown.endswith(' 等 2 個') and shown.count('.py') == 5


def test_turn_start_without_timestamp_still_splits(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """與 split_turns 不同:沒有 timestamp 的真使用者訊息仍是回合起點。"""
    lines = edit_turn(proj) + [user_line('no ts', ts=None),
                               assistant_line(tool_use('Read', file_path='x')), result_line()]
    t = write_jsonl(tmp_path / 't.jsonl', lines)
    assert hook.run(stop_event(t)).stdout == b''


def test_reason_punctuation_bytes() -> None:
    """reason 的全形句號(U+3002)與全形標點沒有被轉成半形:直接檢查原始碼位元組。"""
    raw = (HOOKS_DIR / 'done_gate.py').read_bytes()
    assert '。跑完再收尾'.encode('utf-8') in raw


# ---------- 第 2 輪:規則 A(派 verifier)與規則 B(直接跑了專屬測試) ----------

@pytest.fixture
def proj2(tmp_path: Path) -> Path:
    """契約條目有明確測試指令的專案:ps1 測試、pytest 目錄、關卡自己的測試。"""
    root = tmp_path / 'proj2'
    root.mkdir()
    make_contract(root, {
        'ps 測試': {'command': 'pwsh -NoProfile -File C:\\x\\tests\\test-foo.ps1',
                    'when': ['src/*.ps1']},
        'pytest 測試': {'command': 'python -X utf8 -m pytest C:\\x\\hooks\\bgtask\\tests -q',
                        'when': ['bg/*.py']},
        'gate 測試': {'command': 'pwsh -NoProfile -File C:\\x\\scripts\\tests\\test-quality-gate.ps1',
                    'when': ['gate/*']}})
    return root


def edit_call(proj: Path, rel: str) -> dict:
    """改檔的 assistant 行。"""
    return assistant_line(tool_use('Write', file_path=str(proj / rel.replace('/', os.sep))))


def shell_call(command: str, tool: str = 'Bash') -> dict:
    """指令呼叫的 assistant 行。"""
    return assistant_line(tool_use(tool, command=command))


def block_reason(hook: Hook, lines: list[dict], tmp_path: Path) -> str | None:
    """跑 hook,block 回 reason,放行回 None。"""
    out = hook.run(stop_event(write_jsonl(tmp_path / 't.jsonl', lines))).stdout
    return json.loads(out.decode('utf-8'))['reason'] if out else None


@pytest.mark.parametrize('tool,sub', [('Agent', 'verifier'), ('Task', 'VERIFIER')])
def test_rule_a_verifier_dispatch_passes(proj: Path, hook: Hook, tmp_path: Path, tool: str,
                                         sub: str) -> None:
    """最後一次改檔之後派了 verifier(Agent 或 Task、不分大小寫)-> 放行。"""
    lines = edit_turn(proj, assistant_line(tool_use(tool, subagent_type=sub, prompt='check')))
    assert block_reason(hook, lines, tmp_path) is None


def test_rule_a_other_subagent_still_blocks(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """派的是 implementer -> 不放行。"""
    lines = edit_turn(proj, assistant_line(tool_use('Agent', subagent_type='implementer')))
    assert block_reason(hook, lines, tmp_path) is not None


def test_rule_a_dispatch_before_last_edit_still_blocks(proj: Path, hook: Hook,
                                                       tmp_path: Path) -> None:
    """Agent(verifier)在最後一次改檔之前 -> 不放行。"""
    lines = [user_line('go'), assistant_line(tool_use('Agent', subagent_type='verifier')),
             result_line(), edit_call(proj, 'src/a.py')]
    assert block_reason(hook, lines, tmp_path) is not None


def test_rule_b_ps1_test_run_passes(proj2: Path, hook: Hook, tmp_path: Path) -> None:
    """直接跑了條目的 .ps1 測試(正斜線、大小寫不同)-> 放行。"""
    lines = [user_line('go'), edit_call(proj2, 'src/a.ps1'),
             shell_call('pwsh -File C:/Elsewhere/Tests/TEST-FOO.ps1 | Select -Last 3',
                        'PowerShell')]
    assert block_reason(hook, lines, tmp_path) is None


def test_rule_b_pytest_directory_passes(proj2: Path, hook: Hook, tmp_path: Path) -> None:
    """直接 pytest 了條目的測試目錄(上一層\\最後一層)-> 放行。"""
    lines = [user_line('go'), edit_call(proj2, 'bg/m.py'),
             shell_call('python -m pytest D:/y/hooks/bgtask/tests -q')]
    assert block_reason(hook, lines, tmp_path) is None


def test_rule_b_only_unverified_file_is_listed(proj2: Path, hook: Hook, tmp_path: Path) -> None:
    """兩個違規檔只驗了一個 -> 仍 block,reason 與 -Changed 只含未驗的那個。"""
    lines = [user_line('go'), edit_call(proj2, 'src/a.ps1'), edit_call(proj2, 'bg/m.py'),
             shell_call('pwsh -File C:\\x\\tests\\test-foo.ps1', 'PowerShell')]
    reason = block_reason(hook, lines, tmp_path)
    assert reason is not None
    assert 'm.py' in reason and 'a.ps1' not in reason


def test_rule_b_other_test_does_not_pass(proj2: Path, hook: Hook, tmp_path: Path) -> None:
    """跑的是別的測試(識別字不屬於該檔的條目)-> 不放行。"""
    lines = [user_line('go'), edit_call(proj2, 'src/a.ps1'),
             shell_call('python -m pytest C:\\x\\hooks\\bgtask\\tests')]
    assert block_reason(hook, lines, tmp_path) is not None


def test_rule_b_edit_after_test_run_still_blocks(proj2: Path, hook: Hook, tmp_path: Path) -> None:
    """測試跑在該檔最後一次改動之前 -> 不算已驗。"""
    lines = [user_line('go'), shell_call('pwsh -File C:\\x\\tests\\test-foo.ps1'),
             edit_call(proj2, 'src/a.ps1')]
    assert block_reason(hook, lines, tmp_path) is not None


def test_test_quality_gate_is_not_counted_as_gate_run(proj2: Path, hook: Hook,
                                                      tmp_path: Path) -> None:
    """指令含 test-quality-gate.ps1 不算跑過 quality-gate.ps1(對別的檔仍 block)。"""
    lines = [user_line('go'), edit_call(proj2, 'src/a.ps1'),
             shell_call('pwsh -File C:\\x\\scripts\\tests\\test-quality-gate.ps1')]
    assert block_reason(hook, lines, tmp_path) is not None
    assert done_gate.GATE_RE.search('pwsh -File X:\\scripts\\quality-gate.ps1 -Root y')
    assert done_gate.GATE_RE.search('& "x/QUALITY-GATE.PS1"')
    assert not done_gate.GATE_RE.search('pwsh -File test-quality-gate.ps1')
    assert not done_gate.GATE_RE.search('x_quality-gate.ps1')


def test_extract_identifiers() -> None:
    """識別字:.ps1/.py 檔名與目錄最後兩段;直譯器、選項、quality-gate.ps1 不算。"""
    cmd = ('python.exe -X utf8 -m pytest C:\\a\\hooks\\bgtask\\tests,C:/a/.claude -q '
           '"C:\\a\\Tests\\Run_All.py" pwsh -File C:\\a\\scripts\\quality-gate.ps1 x.txt')
    assert done_gate.extract_identifiers(cmd) == ['bgtask\\tests', 'a\\.claude', 'run_all.py']
    scan = 'pwsh -File C:\\a\\scripts\\check.ps1 -Path C:\\a\\scripts,C:\\a\\hooks'
    assert done_gate.extract_identifiers(scan) == ['check.ps1']


# ---------- D7 對照 1:when 比對,done_gate 與 quality-gate.ps1 逐組相等 ----------

WHEN_CASES = [
    ('src/*.py', 'src/a.py', False),
    ('src/*.py', 'SRC/A.PY', True),
    ('src/*.py', 'src/sub/deep/a.py', False),
    ('src/*', 'src/x/y/z.txt', True),
    ('src\\*.py', 'src/a.py', False),
    ('src/*.py', 'src/a.txt', False),
    ('a.txt', 'a.txt', False),
    ('src/*.py', 'a.py', False),
    ('src/?.py', 'src/ab.py', False),
    ('src/?.py', 'src/a.py', False),
    ('src/[ab].py', 'src/a.py', False),
    ('src/[ab].py', 'src/c.py', False),
    ('docs/*.md', 'docs/readme.md', True),
]


@pytest.mark.skipif(shutil.which('pwsh') is None, reason='需要 pwsh')
@pytest.mark.parametrize('pattern,rel,forward', WHEN_CASES)
def test_when_match_agrees_with_quality_gate(tmp_path: Path, pattern: str, rel: str,
                                             forward: bool) -> None:
    """同一組(樣式、路徑):quality-gate.ps1 是否執行該條 == done_gate 是否判為有專屬測試。"""
    root = tmp_path / 'root'
    root.mkdir()
    make_contract(root, {'target': {'command': 'pwsh -NoProfile -Command "exit 0"',
                                    'when': [pattern]}})
    full = str(root / rel.replace('/', os.sep))
    changed = full.replace('\\', '/') if forward else full
    proc = subprocess.run(['pwsh', '-NoProfile', '-File', str(GATE_PS1), '-Root', str(root),
                           '-Changed', changed], capture_output=True, timeout=60)
    text = proc.stdout.decode('utf-8', errors='replace')
    ran = '--- 檢查項:target' in text
    skipped = '略過(範圍外):target' in text
    assert ran != skipped, text
    verdict = done_gate.evaluate([('Write', {'file_path': full})])
    assert bool(verdict.files) == ran, (pattern, rel, text)


# ---------- D7 對照 2:回合切分,與 loop_telemetry.split_turns 的最後回合起點相同 ----------

def _load_telemetry() -> object:
    """用 importlib 載入 loop_telemetry(只有測試可以這樣做)。"""
    spec = importlib.util.spec_from_file_location('loop_telemetry_under_test', TELEMETRY_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _boundary_fixture(path: Path) -> Path:
    """含真使用者訊息、system-reminder 注入、agent-message、task-notification、tool_result。"""
    reminder = [{'type': 'text', 'text': '<system-reminder>\nhi\n</system-reminder>'}]
    agent_msg = '<agent-message from="abc">\n[Subagent hand-back] report\n</agent-message>'
    lines = [
        user_line('first real question', ts='2026-12-03T01:00:00.000Z'),
        assistant_line(tool_use('Bash', command='before-1')),
        result_line(),
        user_line(reminder, ts='2026-12-03T01:00:05.000Z', isMeta=True),
        {'type': 'attachment', 'isSidechain': False, 'timestamp': '2026-12-03T01:00:06.000Z',
         'attachment': {'type': 'queued_command', 'prompt': agent_msg}},
        user_line(agent_msg, ts='2026-12-03T01:00:07.000Z', origin={'kind': 'task-notification'}),
        user_line('<task-notification>\n<summary>done</summary>\n</task-notification>',
                  ts='2026-12-03T01:00:08.000Z'),
        user_line([{'type': 'text', 'text': 'second real question'}],
                  ts='2026-12-03T01:01:00.000Z', origin={'kind': 'human'}),
        assistant_line(tool_use('Bash', command='after-1')),
        result_line(),
        user_line(reminder, ts='2026-12-03T01:01:05.000Z'),
        user_line('<task-notification>\nx\n</task-notification>', ts='2026-12-03T01:01:06.000Z'),
        assistant_line(tool_use('PowerShell', command='after-2'),
                       tool_use('Edit', file_path='C:\\x\\y.py')),
        result_line(),
    ]
    return write_jsonl(path, lines)


def test_turn_split_agrees_with_loop_telemetry(tmp_path: Path) -> None:
    """最後一個真使用者訊息的行號、其後的工具呼叫,與 split_turns 最後一個回合一致。"""
    path = _boundary_fixture(tmp_path / 'b.jsonl')
    turns = _load_telemetry().split_turns(str(path))  # type: ignore[attr-defined]
    last = turns[-1]
    with open(path, 'rb') as handle:
        user_rows = [no for no, raw in enumerate(handle, 1)
                     if (done_gate.classify_line(raw.rstrip(b'\r\n')) or ('',))[0] == 'user']
    assert len(turns) == len(user_rows) == 2
    assert user_rows[-1] == last.line == 8
    expected = [(b['name'], b['input']) for _, row in last.rows
                for b in _load_telemetry().tool_uses(row)]  # type: ignore[attr-defined]
    assert done_gate.last_turn_events(str(path)) == expected
    assert [name for name, _ in expected] == ['Bash', 'PowerShell', 'Edit']


# ---------- 第 3 輪:逐檔判斷、hx test/full、-Changed 範圍(2026-12-17) ----------

def gate_changed(changed: str) -> dict:
    """跑關卡並指定 -Changed 的指令呼叫。"""
    return shell_call(f'pwsh -NoProfile -File {GATE_PS1} -Root x -Changed {changed} | tail -3')


@pytest.fixture
def home(tmp_path: Path, hook: Hook) -> Path:
    """契約根就是 hook 自己的 .claude 根(hx 預設檢查的對象)。"""
    root = hook.base / 'claude'
    make_contract(root, {'單元測試': {'command': 'pytest', 'when': ['src/*.py']}})
    return root


def test_later_edit_does_not_unverify_earlier_file(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """a.py 改完跑過關卡,之後才改 b.py -> 只列 b.py。"""
    lines = [user_line('go'), edit_call(proj, 'src/a.py'), gate_call(), edit_call(proj, 'src/b.py')]
    reason = block_reason(hook, lines, tmp_path)
    assert reason is not None
    assert 'b.py' in reason and 'a.py' not in reason


def test_verifier_is_checked_per_file(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """a.py 改完派過 verifier,之後才改 b.py -> 只列 b.py。"""
    lines = [user_line('go'), edit_call(proj, 'src/a.py'),
             assistant_line(tool_use('Agent', subagent_type='verifier')),
             edit_call(proj, 'src/b.py')]
    reason = block_reason(hook, lines, tmp_path)
    assert reason is not None
    assert 'b.py' in reason and 'a.py' not in reason


def test_gate_changed_must_list_the_file(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """-Changed 只列了 b.py -> a.py 仍未驗;列到或用變數 -> 放行。"""
    both = [user_line('go'), edit_call(proj, 'src/a.py'), edit_call(proj, 'src/b.py')]
    reason = block_reason(hook, [*both, gate_changed('src/b.py')], tmp_path)
    assert reason is not None
    assert 'a.py' in reason and 'b.py' not in reason
    assert block_reason(hook, [*both, gate_changed('src/a.py,src/b.py')], tmp_path) is None
    assert block_reason(hook, [*both, gate_changed('$files')], tmp_path) is None


@pytest.mark.parametrize('command', [
    'scripts/harness/hx.cmd test', 'python -S -X utf8 scripts/harness/hx.py full 2>&1 | tail -5',
    '( time python -S scripts/harness/hx.py test ) > out.log 2>&1',
    '& "{home}\\scripts\\harness\\hx.cmd" full', 'PYTHONUTF8=1 python hx.py full',
    'cd {home} && scripts/harness/hx.cmd test 2>&1 | tail -3',
    'cd "{home}/scripts/harness"; python -S hx.py test', 'cd "$H" && scripts/harness/hx.cmd full',
    '"C:/Program Files/Python312/python.exe" -S -X utf8 "{home}/scripts/harness/hx.py" test',
    'cd C:/other; cd {home}; python scripts/harness/hx.py test',
    'cd scripts/harness && python hx.py test', 'cd hooks && python ../scripts/harness/hx.py test',
    'cd {home}/hooks && cd .. && scripts/harness/hx.cmd full',
    'timeout 600 python3 hx.py test', "& '{home}/scripts/harness/hx.cmd' full *> out.log"])
def test_hx_full_run_passes(home: Path, hook: Hook, tmp_path: Path, command: str) -> None:
    """hx test / hx full 跑契約的每一條,等同完整關卡 -> 放行。"""
    lines = [user_line('go'), edit_call(home, 'src/a.py'),
             shell_call(command.replace('{home}', str(home)))]
    assert block_reason(hook, lines, tmp_path) is None


@pytest.mark.parametrize('command', [
    'cd C:/loop-sandbox/x && python scripts/harness/hx.py test',
    'C:/sample-fleet/scripts/harness/hx.cmd full', 'HX_ROOT=C:/other hx.cmd test',
    'cd {home}/.. && scripts/harness/hx.cmd test',
    'cd {home} && cd C:/other && scripts/harness/hx.cmd test',
    'cd C:/other && cd sub && python ../scripts/harness/hx.py full',
    'export HX_ROOT=C:/o; hx.cmd test',
    'scripts/harness/hx.cmd fast', 'scripts/harness/hx.cmd test -k hx',
    'scripts/harness/hx.cmd --root D:/other test', 'grep -n test scripts/harness/hx.py',
    'sed -n 1,9p scripts/harness/hx.py; echo test', 'cat hx-test-run1.log',
    'python scripts/hx.py slice a.py:3',
    'hx.cmd where test', 'hx.cmd show test', 'hx.cmd run -- echo full', 'hx.cmd slice full',
    'hx.cmd fast --files test', 'echo hx.cmd full', 'echo "run hx.cmd full"', 'hx.cmd test --help',
    'hx.cmd test -kfoo', 'hx.cmd test "-k" x', 'hx.cmd test -k', 'cmd /c hx.cmd test -k a',
    'git commit -m "ran hx.cmd full"', 'git commit -m "x; hx.cmd full"'])
def test_partial_or_read_only_commands_still_block(home: Path, hook: Hook, tmp_path: Path,
                                                   command: str) -> None:
    """只跑一部分、跑別的專案、只是讀原始碼或 log -> 不算驗過。"""
    lines = [user_line('go'), edit_call(home, 'src/a.py'),
             shell_call(command.replace('{home}', str(home)))]
    assert block_reason(hook, lines, tmp_path) is not None


def test_hx_before_edit_still_blocks(home: Path, hook: Hook, tmp_path: Path) -> None:
    """hx full 跑在改檔之前 -> 不算驗過。"""
    lines = [user_line('go'), shell_call('scripts/harness/hx.cmd full'),
             edit_call(home, 'src/a.py')]
    assert block_reason(hook, lines, tmp_path) is not None


def test_hx_covers_only_its_own_root(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """hx 預設只檢查 .claude;別的專案要帶 --root 指到它才算。"""
    edit = [user_line('go'), edit_call(proj, 'src/a.py')]
    assert block_reason(hook, [*edit, shell_call('hx.cmd full')], tmp_path) is not None
    root = str(proj).replace('\\', '/')
    assert block_reason(hook, [*edit, shell_call(f'hx.cmd --root {root} full')], tmp_path) is None


def test_hx_root_written_with_equals_is_not_accepted(proj: Path, hook: Hook,
                                                     tmp_path: Path) -> None:
    """hx 只認分開寫的 --root,--root=X 會報錯,不算跑過;路徑有空白也要認得。"""
    edit = [user_line('go'), edit_call(proj, 'src/a.py')]
    root = str(proj).replace('\\', '/')
    call = shell_call(f'hx.cmd --root={root} test')
    assert block_reason(hook, [*edit, call], tmp_path) is not None
    spaced = tmp_path / 'my proj'
    (spaced / 'src').mkdir(parents=True)
    make_contract(spaced, {'單元測試': {'command': 'pytest', 'when': ['src/*.py']}})
    lines = [user_line('go'), edit_call(spaced, 'src/a.py'),
             shell_call(f'hx.cmd --root "{spaced}" test')]
    assert block_reason(hook, lines, tmp_path) is None


@pytest.mark.parametrize('changed,verified', [
    ('src/a.py', True), ('"src/a.py;src/b.py"', True), ("'src/b.py','src/a.py'", True),
    ('@("src\\a.py")', True), ('src/test_a.py', False), ('other/a.py', False),
    ('src/b.py 2>$null', False), ('src/b.py 2>&1', False), ('`\n  src/b.py', False),
    ('\\\n  src/a.py', True), ('src/b.py -Root src/a.py', False), ('src/a.py -Root x', True)])
def test_gate_changed_matches_whole_path(proj: Path, hook: Hook, tmp_path: Path, changed: str,
                                         verified: bool) -> None:
    """-Changed 要列到同一個路徑才算,檔名相近或同名不同資料夾都不算。"""
    lines = [user_line('go'), edit_call(proj, 'src/a.py'), gate_changed(changed)]
    assert (block_reason(hook, lines, tmp_path) is None) is verified


def test_gate_changed_accepts_paths_with_spaces(tmp_path: Path, hook: Hook) -> None:
    """專案路徑有空白,用引號包住的 -Changed 要認得。"""
    root = tmp_path / 'my proj'
    (root / 'src').mkdir(parents=True)
    make_contract(root, {'單元測試': {'command': 'pytest', 'when': ['src/*.py']}})
    for quote in '"\'':
        lines = [user_line('go'), edit_call(root, 'src/a.py'),
                 gate_changed(f'{quote}{root / "src" / "a.py"}{quote}')]
        assert block_reason(hook, lines, tmp_path) is None


def test_very_long_cd_chain_is_fast() -> None:
    """上萬個 cd 的指令不可拖到 hook 逾時。"""
    start = time.perf_counter()
    done_gate.covers('cd /c/x && ' + 'cd a && ' * 25000 + 'hx.cmd test', 'C:\\r\\a.py', 'C:\\r')
    assert time.perf_counter() - start < 2


def test_gate_changed_accepts_absolute_paths(proj: Path, hook: Hook, tmp_path: Path) -> None:
    """絕對路徑(正斜線、反斜線、Git Bash 的 /c/ 寫法)都認得。"""
    full = str(proj / 'src' / 'a.py')
    forms = [full, full.replace('\\', '/')]
    if os.name == 'nt':
        forms.append('/' + full[0].lower() + full[2:].replace('\\', '/'))
    for form in forms:
        lines = [user_line('go'), edit_call(proj, 'src/a.py'), gate_changed(form)]
        assert block_reason(hook, lines, tmp_path) is None, form
