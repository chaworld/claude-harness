"""rule_audit.py 的測試:訊息來源、歸類、去重、抽樣、依據測試、更新紀錄解析、結束碼。"""
import datetime as dt
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import rule_audit as ra  # noqa: E402

RULES = [
    {'id': 'r-heredoc', 'guard': 'char-integrity', 'match': ['定界符沒加引號'], 'lessons': ['L117'],
     'status': 'active', 'premise': {'type': 'none', 'why': 'x'}},
    {'id': 'r-secret', 'guard': 'secret-guard', 'match': ['BLOCKED by secret-guard'], 'lessons': [],
     'status': 'active', 'premise': {'type': 'none', 'why': 'x'}},
    {'id': 'r-unlock', 'guard': 'repeat-mistake', 'match': ['.unlock 是所有對話共用'], 'lessons': [],
     'status': 'active', 'premise': {'type': 'none', 'why': 'x'}},
    {'id': 'r-done', 'guard': 'done-gate', 'match': ['本回合改了有專屬測試的檔'], 'lessons': [],
     'status': 'active', 'premise': {'type': 'none', 'why': 'x'}},
    {'id': 'r-left', 'guard': 'leftover', 'match': ['leftover-process:'], 'lessons': [],
     'status': 'active', 'premise': {'type': 'none', 'why': 'x'}},
    {'id': 'r-old', 'guard': 'char-integrity', 'match': ['反斜線跳脫序列'], 'lessons': [],
     'status': 'retired', 'premise': {'type': 'none', 'why': 'x'}},
]
NOW = dt.datetime.now(dt.timezone.utc)


def _ts(seconds: int = 0) -> str:
    return (NOW - dt.timedelta(hours=1) + dt.timedelta(seconds=seconds)).strftime(
        '%Y-%m-%dT%H:%M:%S.000Z')


def _tool(tid: str, cmd: str, sec: int) -> dict:
    return {'type': 'assistant', 'timestamp': _ts(sec), 'sessionId': 's1',
            'message': {'content': [{'type': 'tool_use', 'id': tid, 'name': 'Bash',
                                     'input': {'command': cmd}}]}}


def _post_block(tid: str, text: str, sec: int, event: str = 'PostToolUse') -> dict:
    return {'type': 'attachment', 'timestamp': _ts(sec), 'sessionId': 's1',
            'attachment': {'type': 'hook_blocking_error', 'hookEvent': event, 'toolUseID': tid,
                           'blockingError': {'blockingError': '[python x.py]: ' + text,
                                             'command': 'python x.py'}}}


def _write(tmp_path, rows: list[dict], sub: str = 'proj') -> str:
    projects = tmp_path / 'projects'
    (projects / sub).mkdir(parents=True, exist_ok=True)
    path = projects / sub / 's1.jsonl'
    path.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n',
                    encoding='utf-8')
    return str(projects)


def _collect(projects: str) -> dict:
    since = NOW - dt.timedelta(days=7)
    return ra.collect(ra.transcript_files(projects, since), since, RULES)


def test_four_sources_classified(tmp_path):
    """事後擋下、事前提醒(hook_success)、執行前擋下(tool_result)、收尾回饋都歸到對的規則。"""
    ctx = json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse',
                                             'additionalContext': '提醒:.unlock 是所有對話共用的全域鎖'}})
    rows = [
        _tool('t1', 'cat <<EOF', 0),
        _post_block('t1', '[char-integrity] 指令 : 定界符沒加引號的 heredoc 內有雙反斜線', 1),
        _tool('t2', 'rm .unlock', 2),
        {'type': 'attachment', 'timestamp': _ts(3), 'sessionId': 's1',
         'attachment': {'type': 'hook_success', 'hookEvent': 'PreToolUse', 'toolUseID': 't2',
                        'stdout': ctx}},
        {'type': 'attachment', 'timestamp': _ts(3), 'sessionId': 's1',
         'attachment': {'type': 'hook_additional_context', 'hookEvent': 'PreToolUse',
                        'toolUseID': 't2', 'content': ['提醒:.unlock 是所有對話共用的全域鎖']}},
        _tool('t3', 'cat .env', 4),
        {'type': 'user', 'timestamp': _ts(5), 'sessionId': 's1',
         'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't3', 'is_error': True,
                                  'content': 'PreToolUse:Bash hook error: '
                                             '[pwsh -File secret-guard.ps1]: '
                                             'BLOCKED by secret-guard: this command shape'}]}},
        {'type': 'user', 'timestamp': _ts(400), 'sessionId': 's1',
         'message': {'content': 'Stop hook feedback:\n'
                                '[python C:\\h\\hooks\\leftover_process_hook.py]: '
                                'leftover-process: WINWORD\n[python C:\\h\\hooks\\done_gate.py]: '
                                '本回合改了有專屬測試的檔(a.py)\n[全做 但要確認]: Not all items are done'}},
    ]
    data = _collect(_write(tmp_path, rows))
    got = {k: len(v) for k, v in data['hits'].items()}
    assert got == {'r-heredoc': 1, 'r-secret': 1, 'r-unlock': 1, 'r-done': 1, 'r-left': 1,
                   'r-old': 0}
    assert data['unregistered'] == []  # 目標判定那段不是腳本,略過;additional_context 不重複算
    assert data['hits']['r-heredoc'][0]['trigger'] == 'Bash: cat <<EOF'
    assert data['hits']['r-heredoc'][0]['after'] == ['Bash: rm .unlock', 'Bash: cat .env']


def test_unregistered_and_retired(tmp_path):
    """比對不到的守衛訊息算未登錄;已停用規則的舊訊息仍歸得到。"""
    rows = [_tool('t1', 'x', 0), _post_block('t1', '全新的守衛訊息', 1),
            _tool('t2', 'y', 2), _post_block('t2', '[char-integrity] 指令 : heredoc 內容含反斜線跳脫序列', 3)]
    data = _collect(_write(tmp_path, rows))
    assert len(data['unregistered']) == 1
    assert len(data['hits']['r-old']) == 1


def test_multi_issue_split(tmp_path):
    """字元完整性一次列兩條問題時,各自歸類。"""
    text = ('[char-integrity] 指令 : 定界符沒加引號的 heredoc\n'
            '[char-integrity] 指令 : 某個沒登錄的新問題')
    data = _collect(_write(tmp_path, [_tool('t1', 'x', 0), _post_block('t1', text, 1)]))
    assert len(data['hits']['r-heredoc']) == 1
    assert len(data['unregistered']) == 1


def test_dedup_stop_attachment_and_feedback(tmp_path):
    """同一次收尾的 hook_blocking_error 與 Stop hook feedback 只算一次;隔很久的才再算。"""
    msg = '本回合改了有專屬測試的檔(a.py)'
    fb = {'type': 'user', 'timestamp': _ts(30), 'sessionId': 's1',
          'message': {'content': 'Stop hook feedback:\n'
                                 '[python C:\\h\\hooks\\done_gate.py]: ' + msg}}
    later = dict(fb, timestamp=_ts(900))
    rows = [_post_block('', msg, 0, event='Stop'), fb, later]
    data = _collect(_write(tmp_path, rows))
    assert len(data['hits']['r-done']) == 2


def test_non_error_tool_result_ignored(tmp_path):
    """指令輸出裡剛好印出擋下字樣(例如 grep 對話紀錄)不算。"""
    rows = [_tool('t1', 'grep', 0),
            {'type': 'user', 'timestamp': _ts(1), 'sessionId': 's1',
             'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'is_error': False,
                                      'content': '74 "PreToolUse:Bash hook error: [x]: '
                                                 'BLOCKED by secret-guard'}]}}]
    data = _collect(_write(tmp_path, rows))
    assert data['messages'] == 0


def test_skip_eval_dirs_and_old_lines(tmp_path):
    """評測工作區略過;超出天數的行不算。"""
    old = _post_block('t1', '定界符沒加引號', 0)
    old['timestamp'] = (NOW - dt.timedelta(days=30)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    projects = _write(tmp_path, [old])
    _write(tmp_path, [_post_block('t1', '定界符沒加引號', 0)], sub='C--bench-run')
    assert _collect(projects)['messages'] == 0


def test_cmd_premise_outcomes():
    """cmd 依據:符合=成立、不符=不成立、程式不存在或逾時=無法測試;env 可移除變數。"""
    ok = {'argv': ['{python}', '-c', 'print("hello")'], 'expect': '^hello$'}
    assert ra.run_cmd_premise(ok)[0] == '成立'
    assert ra.run_cmd_premise(dict(ok, expect='^bye$'))[0] == '不成立'
    assert ra.run_cmd_premise({'argv': ['no-such-program-xyz'], 'expect': 'x'})[0] == '無法測試'
    slow = {'argv': ['{python}', '-c', 'import time; time.sleep(5)'], 'expect': 'x', 'timeout': 1}
    assert ra.run_cmd_premise(slow)[0] == '無法測試'
    os.environ['RULE_AUDIT_PROBE'] = '1'
    env_case = {'argv': ['{python}', '-c', 'import os; print(os.environ.get("RULE_AUDIT_PROBE"))'],
                'env': {'RULE_AUDIT_PROBE': None}, 'expect': '^None$'}
    assert ra.run_cmd_premise(env_case)[0] == '成立'


def test_changelog_versions_and_keywords():
    """版本照數字比(2.1.10 > 2.1.9);只看比 verified_version 新的條目。"""
    text = ('# Claude Code changelog\n\n**2.1.10**\n\nDecember 1\n\n* Changed backslash handling\n'
            '**Added**\n* Other\n\n**2.1.9**\n\n* Fixed BACKSLASH bug\n')
    entries = ra.changelog_entries(text)
    assert ('2.1.10', '* Changed backslash handling') in entries
    premise = {'verified_version': '2.1.9', 'keywords': ['backslash']}
    res, note = ra.check_claude_premise(premise, entries)
    assert res == '待確認' and '2.1.10' in note and '2.1.9:' not in note
    assert ra.check_claude_premise(dict(premise, verified_version='2.1.10'), entries)[0] == '成立'
    assert ra.check_claude_premise(premise, None)[0] == '無法測試'


def test_offline_and_retired_premises():
    """--offline 不跑指令也不抓網路;已停用規則不測。"""
    rules = [dict(RULES[0], premise={'type': 'cmd', 'argv': ['no-such'], 'expect': 'x'}),
             dict(RULES[1], premise={'type': 'claude', 'verified_version': '1.0.0',
                                     'keywords': ['a']}),
             RULES[5]]
    res = ra.check_premises(rules, offline=True)
    assert [res[r['id']][0] for r in rules] == ['未測', '未測', '已停用']


def test_main_exit_codes_and_summary(tmp_path):
    """登錄表壞掉回 2;正常時寫報告與摘要。"""
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json', encoding='utf-8')
    assert ra.main(['--rules', str(bad), '--projects-dir', str(tmp_path), '--out-dir',
                    str(tmp_path / 'o')]) == 2
    rules = tmp_path / 'rules.json'
    rules.write_text(json.dumps({'rules': RULES}, ensure_ascii=False), encoding='utf-8')
    projects = _write(tmp_path, [_tool('t1', 'x', 0), _post_block('t1', '全新的守衛訊息', 1)])
    out = tmp_path / 'sum.json'
    assert ra.main(['--rules', str(rules), '--projects-dir', projects, '--out-dir',
                    str(tmp_path / 'o'), '--json', str(out), '--offline']) == 0
    summary = json.loads(out.read_text(encoding='utf-8'))
    assert summary['unregistered'] == 1 and summary['failed'] == 0
    assert (tmp_path / 'o' / summary['report']).exists()


@pytest.mark.parametrize('broken', [
    {'rules': []},
    {'rules': [dict(RULES[0], id='a'), dict(RULES[1], id='a')]},
    {'rules': [dict(RULES[0], match=[])]},
    {'rules': [dict(RULES[0], premise={'type': 'cmd', 'argv': ['x']})]},
    {'rules': [dict(RULES[0], premise={'type': 'claude', 'keywords': ['x']})]},
    {'rules': [dict(RULES[0], status='maybe')]},
])
def test_load_rules_rejects(tmp_path, broken):
    """id 重複、match 空、依據欄位不齊、status 不對都擋下。"""
    path = tmp_path / 'r.json'
    path.write_text(json.dumps(broken), encoding='utf-8')
    with pytest.raises(ra.RuleFileError):
        ra.load_rules(str(path))


def test_real_registry_is_valid():
    """實際的 rules.json 格式正確,而且沒有兩條規則的 match 互相包含造成誤歸。"""
    rules = ra.load_rules(os.path.join(os.path.dirname(HERE), 'rules.json'))
    assert len(rules) >= 40
    for rule in rules:
        for m in rule['match']:
            assert ra.classify(m, rules) == rule['id'], (rule['id'], m)
