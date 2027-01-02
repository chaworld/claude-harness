"""stop_judge.py 的測試:放行條件、擋下次數、出錯放行、逐字稿讀取。

全部用 tmp_path:hook 以複本執行,claude 換成假的 Python 腳本(照環境變數回固定輸出),
計數檔靠把 TEMP 指到暫存目錄隔離。真實模型的判斷準確度不在這裡測。
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOOKS_DIR))
import stop_judge  # noqa: E402

FAKE_CLAUDE = '''import json, os, subprocess, sys, time
base = os.path.dirname(os.path.abspath(__file__))
prompt = sys.stdin.buffer.read().decode('utf-8')
with open(os.path.join(base, 'calls.jsonl'), 'a', encoding='utf-8') as handle:
    handle.write(json.dumps({'argv': sys.argv[1:], 'prompt': prompt,
        'claude_env': sorted(k for k in os.environ
                             if k.upper().startswith(('CLAUDE', 'ANTHROPIC'))),
        'child': os.environ.get('STOP_JUDGE_CHILD')}) + '\\n')
reply = open(os.path.join(base, 'reply.txt'), encoding='utf-8').read()
if reply == 'SLEEP':
    time.sleep(20)
if reply == 'GRANDCHILD':
    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(12)'])
    time.sleep(20)
sys.stdout.buffer.write(reply.encode('utf-8'))
'''


def verdict_text(verdict: str = 'continue', **extra: object) -> str:
    """假 claude 的標準輸出(--output-format json 的形狀)。"""
    inner = {'verdict': verdict, 'rule': 'A', 'reason': '第 3 項沒做', 'next': '更新 README'}
    outer = {'type': 'result', 'is_error': False, 'result': json.dumps(inner, ensure_ascii=False)}
    return json.dumps(dict(outer, **extra), ensure_ascii=False)


def user(content: object, uuid: str = 'u1', **extra: object) -> dict:
    """使用者訊息行。"""
    return dict({'isSidechain': False, 'type': 'user', 'uuid': uuid,
                 'message': {'role': 'user', 'content': content}}, **extra)


def assistant(*blocks: dict, **extra: object) -> dict:
    """assistant 行。"""
    return dict({'isSidechain': False, 'type': 'assistant',
                 'message': {'role': 'assistant', 'content': list(blocks)}}, **extra)


def text(value: str) -> dict:
    """文字區塊。"""
    return {'type': 'text', 'text': value}


def tool(name: str, tool_id: str = 't1', **data: object) -> dict:
    """tool_use 區塊。"""
    return {'type': 'tool_use', 'id': tool_id, 'name': name, 'input': data}


def result(content: str, tool_id: str = 't1', **extra: object) -> dict:
    """tool_result 行。"""
    block = {'type': 'tool_result', 'tool_use_id': tool_id, 'content': content}
    return user([dict(block, **extra)], uuid='r')


def write_jsonl(path: Path, lines: list[dict]) -> Path:
    """寫成緊湊 JSONL(和真實逐字稿相同)。"""
    body = ''.join(json.dumps(o, ensure_ascii=False, separators=(',', ':')) + '\n' for o in lines)
    path.write_text(body, encoding='utf-8', newline='\n')
    return path


class Hook:
    """在暫存目錄裡以 stop_judge.py 複本執行 Stop hook。"""

    def __init__(self, base: Path) -> None:
        self.hooks = base / 'claude' / 'hooks'
        self.hooks.mkdir(parents=True)
        for name in ('stop_judge.py', 'done_gate.py'):
            shutil.copy2(HOOKS_DIR / name, self.hooks / name)
        self.temp = base / 'temp'
        self.temp.mkdir()
        self.fake = base / 'fake' / 'claude.py'
        self.fake.parent.mkdir()
        self.fake.write_text(FAKE_CLAUDE, encoding='utf-8')
        self.log = base / 'claude' / 'logs' / 'stop-judge.log'
        self.transcript = write_jsonl(base / 't.jsonl', [user('做三件事')])
        self.config()
        self.reply(verdict_text())

    def config(self, **extra: object) -> None:
        """寫設定檔。"""
        data = dict({'mode': 'block', 'claude_exe': str(self.fake)}, **extra)
        (self.hooks / 'stop_judge.json').write_text(json.dumps(data), encoding='utf-8')

    def reply(self, value: str) -> None:
        """設定假 claude 的輸出。"""
        (self.fake.parent / 'reply.txt').write_text(value, encoding='utf-8')

    def calls(self) -> list[dict]:
        """假 claude 被呼叫的紀錄。"""
        path = self.fake.parent / 'calls.jsonl'
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()]

    def run(self, raw: 'bytes | None' = None, env: 'dict | None' = None,
            **extra: object) -> 'dict | None':
        """餵 Stop 事件;回傳擋下的 JSON,放行回 None。結束碼必須是 0。"""
        event = dict({'hook_event_name': 'Stop', 'session_id': 's1', 'cwd': str(self.temp),
                      'transcript_path': str(self.transcript), 'stop_hook_active': False,
                      'last_assistant_message': '做了兩件,第三件之後再補。'}, **extra)
        command = [sys.executable, '-S', '-X', 'utf8', str(self.hooks / 'stop_judge.py')]
        full_env = dict(os.environ, TEMP=str(self.temp), TMP=str(self.temp),
                        CLAUDE_CODE_ENTRYPOINT='claude-desktop')
        full_env.update(env or {})
        data = raw if raw is not None else json.dumps(event).encode('utf-8')
        done = subprocess.run(command, input=data,
                              capture_output=True, timeout=30, check=False, env=full_env)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout) if done.stdout else None


@pytest.fixture
def hook(tmp_path: Path) -> Hook:
    """block 模式的 hook。"""
    return Hook(tmp_path)


def test_block_gives_reason_and_next_step(hook: Hook) -> None:
    out = hook.run()
    assert out is not None and out['decision'] == 'block'
    assert '第 3 項沒做' in out['reason'] and '更新 README' in out['reason']
    assert '不是使用者的授權' in out['reason']
    assert '部署' in out['reason'] and '安裝系統軟體' in out['reason']
    assert 'BLOCK' in hook.log.read_text(encoding='utf-8')


def test_allow_is_silent(hook: Hook) -> None:
    hook.reply(verdict_text('allow'))
    assert hook.run() is None
    assert 'ALLOW' in hook.log.read_text(encoding='utf-8')


def test_max_two_blocks_per_user_message(hook: Hook) -> None:
    assert hook.run() is not None
    assert hook.run(stop_hook_active=True) is not None
    assert hook.run(stop_hook_active=True) is None
    assert len(hook.calls()) == 2


def test_new_user_message_resets_count(hook: Hook) -> None:
    for _ in range(3):
        hook.run()
    write_jsonl(hook.transcript, [user('做三件事'), user('再做一件', uuid='u2')])
    assert hook.run() is not None


def test_active_stop_keeps_count_even_if_key_differs(hook: Hook) -> None:
    for _ in range(2):
        hook.run()
    write_jsonl(hook.transcript, [user('做三件事', uuid='other')])
    assert hook.run(stop_hook_active=True) is None


@pytest.mark.parametrize('reply', ['', '不是 JSON', '{"result":"沒有判定"}', verdict_text('maybe'),
                                   verdict_text(is_error=True), '[]', 'null'])
def test_unreadable_output_allows_and_warns_once_a_day(hook: Hook, reply: str) -> None:
    hook.reply(reply)
    warned = hook.run()
    assert warned is not None and list(warned) == ['systemMessage']
    assert hook.run() is None
    assert 'ERROR' in hook.log.read_text(encoding='utf-8')


def test_call_failure_logs_codes_without_content(hook: Hook) -> None:
    hook.reply('{"is_error":true,"api_error_status":429,"subtype":"success","result":"機密內容"}')
    hook.run()
    log = hook.log.read_text(encoding='utf-8')
    assert 'CALL-FAIL\tis-error\texit=0\tstatus=429\tsubtype=success' in log
    assert '機密內容' not in log
    hook.reply('不是 JSON')
    hook.run()
    assert 'CALL-FAIL\tnot-json' in hook.log.read_text(encoding='utf-8')


def test_timeout_allows(hook: Hook) -> None:
    hook.config(timeout_sec=1)
    hook.reply('SLEEP')
    warned = hook.run()
    assert warned is not None and list(warned) == ['systemMessage']
    assert 'TimeoutExpired' in hook.log.read_text(encoding='utf-8')


def test_timeout_is_hard_even_if_grandchild_holds_output(hook: Hook) -> None:
    hook.config(timeout_sec=1)
    hook.reply('GRANDCHILD')
    started = time.monotonic()
    warned = hook.run()
    assert time.monotonic() - started < 6
    assert warned is not None and list(warned) == ['systemMessage']


def test_missing_claude_allows(hook: Hook) -> None:
    hook.config(claude_exe=str(hook.temp / 'none.exe'))
    warned = hook.run()
    assert warned is not None and list(warned) == ['systemMessage']
    assert 'FileNotFoundError' in hook.log.read_text(encoding='utf-8')


@pytest.mark.parametrize('raw', [b'', b'null', b'[]', b'{bad', b'\xff\xfe'])
def test_bad_stdin_allows(hook: Hook, raw: bytes) -> None:
    assert hook.run(raw=raw) is None
    assert hook.calls() == []


def test_log_mode_records_only(hook: Hook) -> None:
    hook.config(mode='log')
    assert hook.run() is None
    assert 'WOULD-BLOCK' in hook.log.read_text(encoding='utf-8')


def test_unknown_mode_is_log_and_off_never_calls(hook: Hook) -> None:
    hook.config(mode='???')
    assert hook.run() is None and len(hook.calls()) == 1
    hook.config(mode='off')
    assert hook.run() is None and len(hook.calls()) == 1


@pytest.mark.parametrize('extra', [
    {'cwd': 'C:\\x\\eval-cwd\\a'}, {'last_assistant_message': ''}, {'last_assistant_message': None},
    {'transcript_path': 'C:\\none.jsonl'}, {'transcript_path': None},
    {'background_tasks': [{'type': 'subagent', 'status': 'running'}]},
])
def test_skips_without_calling_judge(hook: Hook, extra: dict) -> None:
    assert hook.run(**extra) is None
    assert hook.calls() == []


def test_background_shell_is_reported_not_skipped(hook: Hook) -> None:
    hook.run(background_tasks=[{'type': 'shell', 'description': 'npm run dev'}])
    assert 'shell: npm run dev' in hook.calls()[0]['prompt']


def test_child_never_recurses(hook: Hook) -> None:
    assert hook.run(env={'STOP_JUDGE_CHILD': '1'}) is None
    assert hook.calls() == []


def test_headless_session_is_skipped_unless_enabled(hook: Hook) -> None:
    headless = {'CLAUDE_CODE_ENTRYPOINT': 'sdk-cli'}
    assert hook.run(env=headless) is None and hook.calls() == []
    hook.config(check_headless=True)
    assert hook.run(env=headless) is not None


def test_child_is_read_only_and_clean_env(hook: Hook) -> None:
    hook.run(env={'CLAUDE_CODE_SESSION_ID': 'parent'})
    call = hook.calls()[0]
    assert call['argv'][call['argv'].index('--tools') + 1] == 'Read,Grep,Glob'
    assert '--safe-mode' in call['argv'] and '--no-session-persistence' in call['argv']
    assert call['claude_env'] == [] and call['child'] == '1'


def test_read_turn_collects_only_this_turn(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / 't.jsonl', [
        user('更早', uuid='u0'), assistant(text('更早的回覆')),
        user('上一輪', uuid='u1'), assistant(text('中間')), assistant(text('上一輪的結論')),
        user('<system-reminder>雜訊</system-reminder>這一輪', uuid='u2', origin={'kind': 'human'}),
        assistant(tool('Read', file_path='a.py')), result('ok'),
        user('hook 回饋', uuid='m', isMeta=True),
        user('壓縮摘要', uuid='c', isCompactSummary=True),
        {'type': 'attachment', 'attachment': {'type': 'queued_command', 'prompt': '補充一點',
                                              'origin': {'kind': 'human'}}},
        {'type': 'attachment', 'attachment': {'type': 'queued_command', 'prompt': '系統通知',
                                              'origin': {'kind': 'task'}}},
        assistant(tool('AskUserQuestion', 't2', questions=[])), result('選了甲案', 't2'),
        assistant(tool('Bash', 't3', command='pytest', description='跑測試')),
        result('壞了', 't3', is_error=True),
        assistant(tool('Edit', 't4', file_path='子代理.py'), isSidechain=True),
    ])
    turn = stop_judge.read_turn(str(path))
    assert (turn.key, turn.user) == ('u2', '這一輪')
    assert (turn.prev_user, turn.prev_reply) == ('上一輪', '上一輪的結論')
    assert turn.extra == ['途中補充:補充一點', '選單回答:選了甲案']
    assert turn.tools == ['Read: a.py',
                          'AskUserQuestion: {"questions": []}',
                          'Bash: 跑測試 | pytest [失敗]']


def test_prompt_keeps_tail_of_long_reply() -> None:
    prompt = stop_judge.build_prompt(stop_judge.Turn(user='問'), '頭' + 'x' * 50000 + '要我繼續嗎?', [])
    assert '要我繼續嗎?' in prompt and '頭' in prompt and len(prompt) < 12000


def test_parse_verdict_accepts_surrounding_text() -> None:
    assert stop_judge.parse_verdict('```json\n{"verdict":"allow"}\n```') == {
        'verdict': 'allow', 'rule': '', 'reason': '', 'next': '',
        'terms': [], 'result_first': True, 'ask_unclear': False, 'asks': []}


LONG = '這一輪的工作已經做完,結果如下。' * 25


def unclear_text(verdict: str = 'allow', **extra: object) -> str:
    """假 claude 的輸出:工作可以停,但列了看不懂的詞。"""
    inner = dict({'verdict': verdict, 'rule': '1', 'reason': '做完了', 'next': '',
                  'terms': ['反例層', '口徑甲', '候選乙', '判準丙'], 'result_first': True,
                  'ask_unclear': False}, **extra)
    return json.dumps({'type': 'result', 'is_error': False,
                       'result': json.dumps(inner, ensure_ascii=False)}, ensure_ascii=False)


JARGON = LONG + '反例層已補,口徑甲改成候選乙,判準丙不變。'


def test_unclear_reply_is_sent_back_once(hook: Hook) -> None:
    hook.reply(unclear_text())
    out = hook.run(last_assistant_message=JARGON)
    assert out is not None and out['decision'] == 'block'
    assert '看不懂' in out['reason'] and '反例層' in out['reason']
    assert '還不該停' not in out['reason']
    assert hook.run(last_assistant_message=JARGON, stop_hook_active=True) is None
    log = hook.log.read_text(encoding='utf-8')
    assert '\tUNCLEAR\t' in log and '\tUNCLEAR-AGAIN\t' in log


def test_unclear_and_unfinished_share_one_block(hook: Hook) -> None:
    hook.reply(unclear_text('continue', next='更新 README'))
    out = hook.run(last_assistant_message=JARGON)
    assert '更新 README' in out['reason'] and '反例層' in out['reason']


def test_readable_can_be_turned_off(hook: Hook) -> None:
    hook.config(readable=False)
    hook.reply(unclear_text())
    assert hook.run(last_assistant_message=JARGON) is None


def test_log_mode_does_not_block_unclear(hook: Hook) -> None:
    hook.config(mode='log')
    hook.reply(unclear_text())
    assert hook.run(last_assistant_message=JARGON) is None
    assert 'UNCLEAR' in hook.log.read_text(encoding='utf-8')


def judged(**extra: object) -> dict:
    """parse_verdict 的結果。"""
    return dict({'terms': [], 'result_first': True, 'ask_unclear': False}, **extra)


@pytest.mark.parametrize(('verdict', 'reply', 'said', 'hit'), [
    (judged(terms=['反例層', '口徑甲', '候選乙', '判準丙']), JARGON, '', True),
    (judged(terms=['反例層', '口徑甲', '候選乙', '判準丙']), JARGON, '判準丙和候選乙是什麼', False),
    (judged(terms=['不存在一', '不存在二', '不存在三', '不存在四']), JARGON, '', False),
    (judged(terms=['反例層', '口徑甲']), JARGON, '', False),
    (judged(terms=['反例層', '口徑甲'], result_first=False), JARGON, '', True),
    (judged(terms=['反例層', '口徑甲'], ask_unclear=True), JARGON, '', True),
    (judged(result_first=False, ask_unclear=True), JARGON, '', False),
    (judged(terms=['反例層', '口徑甲', '候選乙', '判準丙']), '反例層口徑甲候選乙判準丙', '', False),
    (judged(), LONG + '請用 A4 紙列印,H1 標題放大,M4 晶片和 H100 都能跑。', '', False),
    (judged(terms=['R7', 'D5', 'L353', 'M2']), LONG + '```\nR7 D5 L353 M2\n```', '', False),
    (judged(terms=['R7', 'D5', 'L353', 'M2']),
     LONG + '[a](x/R7/M2) https://x.tw/D5/L353', '', False),
    (judged(terms=['反例層', '口徑甲', '候選乙', '判準丙']), '詳見https://x.tw/a,' + JARGON, '', True),
    (judged(terms=['反例層', '口徑甲', '候選乙', '判準丙']), '在C:\\a\\b.txt,' + JARGON, '', True),
])
def test_unclear_points(verdict: dict, reply: str, said: str, hit: bool) -> None:
    assert bool(stop_judge.unclear_points(verdict, reply, said)) is hit


def test_old_state_file_without_unclear_count(hook: Hook) -> None:
    folder = hook.temp / 'claude-stop-judge'
    folder.mkdir()
    (folder / 's1.json').write_text('{"key": "u1", "blocks": 1}', encoding='utf-8')
    hook.reply(unclear_text())
    assert hook.run(last_assistant_message=JARGON) is not None


def test_unclear_does_not_use_up_unfinished_blocks(hook: Hook) -> None:
    hook.reply(unclear_text())
    assert hook.run(last_assistant_message=JARGON) is not None
    hook.reply(verdict_text())
    assert hook.run(stop_hook_active=True) is not None
    assert hook.run(stop_hook_active=True) is not None
    assert hook.run(stop_hook_active=True) is None


def test_never_blocks_more_than_three_times(hook: Hook) -> None:
    hook.reply(unclear_text('continue'))
    outs = [hook.run(last_assistant_message=JARGON, stop_hook_active=n > 0) for n in range(5)]
    assert [o is not None for o in outs] == [True, True, False, False, False]


def asks_text(quote: str = '做三件事', status: str = 'missing', verdict: str = 'allow') -> str:
    """假 claude 的輸出:列了一條沒做到的要求。"""
    return unclear_text(verdict, terms=[], asks=[
        {'quote': quote, 'status': status, 'why': '只做了兩件'}])


def test_broken_ask_is_sent_back_once(hook: Hook) -> None:
    hook.reply(asks_text())
    out = hook.run()
    assert out is not None and '做三件事' in out['reason'] and '只做了兩件' in out['reason']
    assert '不是使用者的授權' in out['reason'] and '還不該停' not in out['reason']
    assert hook.run(stop_hook_active=True) is None
    log = hook.log.read_text(encoding='utf-8')
    assert '\tASKS\t' in log and '\tASKS-AGAIN\t' in log


@pytest.mark.parametrize('quote,status', [
    ('做四件事', 'missing'), ('做三', 'missing'), ('做三件事', 'done'), ('做三件事', 'unsure')])
def test_ask_without_real_quote_or_status_is_ignored(hook: Hook, quote: str, status: str) -> None:
    hook.reply(asks_text(quote, status))
    assert hook.run() is None


def test_quote_may_differ_in_spacing(hook: Hook) -> None:
    hook.reply(asks_text('「做 三件事」'))
    assert hook.run() is not None


def test_asks_can_be_turned_off(hook: Hook) -> None:
    hook.config(asks=False)
    hook.reply(asks_text())
    assert hook.run() is None


@pytest.mark.parametrize('asks', [None, 'x', [1, {'quote': 3}], [{}]])
def test_malformed_asks_are_ignored(asks: object) -> None:
    found = stop_judge.parse_verdict(json.dumps({'verdict': 'allow', 'asks': asks}))
    assert found is not None and stop_judge.broken_asks(found, '做三件事') == []


def test_all_reasons_together_do_not_use_up_later_blocks(hook: Hook) -> None:
    hook.reply(unclear_text('continue', asks=[
        {'quote': '做三件事', 'status': 'missing', 'why': '只做了兩件'}]))
    outs = [hook.run(last_assistant_message=JARGON, stop_hook_active=n > 0) for n in range(5)]
    assert [o is not None for o in outs] == [True, True, False, False, False]
    assert '反例層' in outs[0]['reason'] and '做三件事' in outs[0]['reason']
    assert '反例層' not in outs[1]['reason'] and '做三件事' not in outs[1]['reason']


def test_earlier_messages_and_edits_reach_the_judge(tmp_path: Path) -> None:
    lines = [user('以後都用繁體中文', uuid='a'), assistant(text('好')),
             user('改首頁', uuid='b'), assistant(text('改好了')),
             user('再改頁尾', uuid='c'),
             assistant(tool('Write', 'e1', file_path='C:/a/foot.html', content='<footer>2026')),
             assistant(tool('Edit', 'e2', file_path='C:/a/bad.html', new_string='沒寫進去')),
             result('失敗', 'e2', is_error=True), assistant(text('完成'))]
    turn = stop_judge.read_turn(str(write_jsonl(tmp_path / 't.jsonl', lines)))
    assert turn.earlier == ['以後都用繁體中文'] and turn.prev_user == '改首頁'
    prompt = stop_judge.build_prompt(turn, '完成', [])
    assert '以後都用繁體中文' in prompt and '<footer>2026' in prompt and '沒寫進去' not in prompt


def test_long_edits_and_old_messages_are_capped(tmp_path: Path) -> None:
    lines = [user('第%d則' % n, uuid=str(n)) for n in range(20)]
    lines += [assistant(tool('Write', 'w%d' % n, file_path='C:/a/%d.md' % n, content='字' * 5000))
              for n in range(20)]
    turn = stop_judge.read_turn(str(write_jsonl(tmp_path / 't.jsonl', lines)))
    assert turn.earlier == ['第%d則' % n for n in range(10, 18)]
    assert sum(map(len, turn.edits)) <= stop_judge.MAX_EDITS_CHARS and '19.md' in turn.edits[-1]


def test_different_reasons_never_block_more_than_three_times(hook: Hook) -> None:
    outs = []
    for answer in (asks_text(), unclear_text(), verdict_text(), verdict_text(), verdict_text()):
        hook.reply(answer)
        outs.append(hook.run(last_assistant_message=JARGON, stop_hook_active=bool(outs)))
    assert [o is not None for o in outs] == [True, True, True, False, False]


def test_prompt_without_asks_is_unchanged() -> None:
    assert 'asks' not in stop_judge.system_prompt(False)
    text = stop_judge.system_prompt(True)
    assert '"asks":[{' in text and text.endswith('}') and '逐條對照' in text
