"""layout_gate.py 的測試:找成品、對雜湊、擋下次數、放行條件。

全部用 tmp_path:hook 以複本執行,TEMP 與報告資料夾都指到暫存目錄。
"""
import hashlib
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
import layout_gate  # noqa: E402

START = '2026-12-24T01:00:00.000Z'


def line(kind: str, content: object, **extra: object) -> str:
    """一行 transcript(緊湊 JSON,和真實逐字稿相同)。"""
    data = dict({'type': kind, 'message': {'role': kind, 'content': content}}, **extra)
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'))


def tool(name: str, **data: object) -> dict:
    """tool_use 區塊。"""
    return {'type': 'tool_use', 'id': 't', 'name': name, 'input': data}


class Gate:
    """在暫存目錄裡以 layout_gate.py 複本執行 Stop hook。"""

    def __init__(self, base: Path) -> None:
        self.hooks = base / 'claude' / 'hooks'
        self.hooks.mkdir(parents=True)
        for name in ('layout_gate.py', 'stop_judge.py', 'done_gate.py'):
            shutil.copy2(HOOKS_DIR / name, self.hooks / name)
        self.temp, self.work, self.reports = base / 'temp', base / 'work', base / 'reports'
        for folder in (self.temp, self.work, self.reports):
            folder.mkdir()
        self.transcript = base / 't.jsonl'
        self.log = base / 'claude' / 'logs' / 'layout-gate.log'
        self.mode('block')
        self.turn()

    def mode(self, value: str) -> None:
        """設定模式。"""
        (self.hooks / 'layout_gate.json').write_text(json.dumps({'mode': value}), encoding='utf-8')

    def turn(self, *tools: dict, stamp: str = START) -> None:
        """寫逐字稿:一則使用者訊息加上這一輪的工具呼叫。"""
        lines = [line('user', '做網頁', timestamp=stamp)]
        lines += [line('assistant', [t]) for t in tools]
        self.transcript.write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def page(self, name: str = 'index.html', body: str = '<p>頁面</p>') -> Path:
        """在工作資料夾放一個檔。"""
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')
        return path

    def report(self, path: Path, **extra: object) -> None:
        """替這個檔目前的內容寫檢查報告。"""
        name = hashlib.sha256(path.read_bytes()).hexdigest()[:32]
        data = dict({'must': [], 'look': 'ok', 'error': ''}, **extra)
        (self.reports / (name + '.json')).write_text(json.dumps(data), encoding='utf-8')

    def run(self, reply: str = '做好了', env: 'dict | None' = None,
            **extra: object) -> 'str | None':
        """餵 Stop 事件;擋下時回傳理由,放行回 None。"""
        event = dict({'session_id': 's', 'cwd': str(self.work), 'stop_hook_active': False,
                      'transcript_path': str(self.transcript), 'last_assistant_message': reply},
                     **extra)
        full = dict(os.environ, TEMP=str(self.temp), TMP=str(self.temp),
                    LAYOUT_STATE=str(self.reports), CLAUDE_CODE_ENTRYPOINT='claude-desktop')
        full.pop('STOP_JUDGE_CHILD', None)
        full.update(env or {})
        script = str(self.hooks / 'layout_gate.py')
        done = subprocess.run([sys.executable, '-S', '-X', 'utf8', script],
                              input=json.dumps(event).encode('utf-8'), capture_output=True,
                              timeout=30, check=False, env=full)
        assert done.returncode == 0, done.stderr
        if not done.stdout:
            return None
        out = json.loads(done.stdout)
        assert out['decision'] == 'block'
        return out['reason']


@pytest.fixture
def gate(tmp_path: Path) -> Gate:
    """block 模式的 hook。"""
    return Gate(tmp_path)


def test_unchecked_page_is_blocked_with_command(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    reason = gate.run()
    assert reason is not None
    assert 'layout_check.py' in reason and str(page) in reason


def test_checked_page_passes(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    gate.report(page)
    assert gate.run() is None
    assert 'PASS' in gate.log.read_text(encoding='utf-8')


def test_change_after_check_needs_new_check(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Edit', file_path=str(page), new_string='x'))
    gate.report(page)
    page.write_text('<p>改過</p>', encoding='utf-8')
    assert gate.run() is not None


def test_open_must_items_are_listed(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    gate.report(page, must=['字太小:三成的字小於 12px'])
    reason = gate.run()
    assert reason is not None and '字太小' in reason


@pytest.mark.parametrize('extra,blocked', [
    ({'look': 'skipped'}, True),
    ({'look': 'error'}, False),
    ({'error': 'Chrome 開不起來', 'look': 'skipped'}, False),
])
def test_incomplete_checks(gate: Gate, extra: dict, blocked: bool) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    gate.report(page, **extra)
    assert (gate.run() is not None) is blocked


def test_broken_report_counts_as_unchecked(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    name = hashlib.sha256(page.read_bytes()).hexdigest()[:32]
    (gate.reports / (name + '.json')).write_text('{壞掉', encoding='utf-8')
    assert gate.run() is not None


def test_at_most_two_blocks_then_new_message_resets(gate: Gate) -> None:
    page = gate.page()
    edit = tool('Write', file_path=str(page), content='x')
    gate.turn(edit)
    assert [gate.run() is not None for _ in range(3)] == [True, True, False]
    gate.turn(edit, stamp='2026-12-24T02:00:00.000Z')
    assert gate.run() is not None


def test_active_stop_keeps_count(gate: Gate) -> None:
    page = gate.page()
    edit = tool('Write', file_path=str(page), content='x')
    gate.turn(edit)
    gate.run()
    gate.run()
    gate.turn(edit, stamp='2026-12-24T02:00:00.000Z')
    assert gate.run(stop_hook_active=True) is None


def test_deleted_file_is_ignored(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    page.unlink()
    assert gate.run() is None


@pytest.mark.parametrize('reply', [
    '簡報在 [報告](成品/我的 簡報(終版).pptx)', '簡報在 [報告](成品/我的%20簡報(終版).pptx)',
    '簡報在 `成品/我的 簡報(終版).pptx`', '簡報在 {full},請打開'])
def test_built_file_mentioned_in_reply(gate: Gate, reply: str) -> None:
    path = gate.page('成品/我的 簡報(終版).pptx')
    reason = gate.run(reply.format(full=path))
    assert reason is not None and path.name in reason


def test_deck_and_its_pdf_are_checked_once(gate: Gate) -> None:
    deck, pdf = gate.page('報告.pptx'), gate.page('報告.pdf', '%PDF')
    reason = gate.run('做好了:`報告.pptx`、`報告.pdf`')
    assert reason is not None and str(pdf) in reason and str(deck) not in reason


def test_old_or_downloaded_file_in_reply_is_ignored(gate: Gate) -> None:
    path = gate.page('論文.pdf')
    gate.turn(tool('Bash', command='curl -o 論文.pdf https://example.com/a.pdf'))
    assert gate.run('存在 `論文.pdf`') is None
    gate.turn()
    old = time.time() - 10 * 365 * 86400
    os.utime(path, (old, old))
    assert gate.run('存在 `論文.pdf`') is None


def test_published_and_sent_files(gate: Gate) -> None:
    page, image = gate.page('temp-page.html'), gate.page('圖.png')
    gate.turn(tool('mcp__claude-artifacts__publish_files',
                   files=[{'as': 'index.html', 'path': str(page)}]))
    assert gate.run() is not None
    gate.turn(tool('SendUserFile', files=[str(image)], status='normal'))
    assert gate.run() is None


@pytest.mark.parametrize('name,text,hit', [
    ('app.css', 'a{}', True), ('App.tsx', '<div className="x">', True),
    ('App.tsx', 'const total = items.length', False), ('main.py', 'x = 1', False),
    ('tests/page.html', '<p>', False), ('dist/index.html', '<p>', False)])
def test_which_edits_count(gate: Gate, name: str, text: str, hit: bool) -> None:
    path = gate.page(name)
    gate.turn(tool('Edit', file_path=str(path), new_string=text))
    assert (gate.run() is not None) is hit


def test_style_source_asks_for_covers(gate: Gate) -> None:
    path = gate.page('app.css')
    gate.turn(tool('Edit', file_path=str(path), new_string='a{}'))
    assert '--covers' in (gate.run() or '')


def test_scratch_edit_is_ignored(gate: Gate) -> None:
    path = gate.temp / 'try.html'
    path.write_text('<p>', encoding='utf-8')
    gate.turn(tool('Write', file_path=str(path), content='x'))
    assert gate.run() is None


@pytest.mark.parametrize('extra,env', [
    ({'cwd': 'C:/x/eval-cwd/1'}, {}), ({'transcript_path': 'C:/none.jsonl'}, {}),
    ({'background_tasks': [{'type': 'subagent'}]}, {}),
    ({}, {'STOP_JUDGE_CHILD': '1'}), ({}, {'CLAUDE_CODE_ENTRYPOINT': 'sdk-cli'})])
def test_skips(gate: Gate, extra: dict, env: dict) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    assert gate.run(env=env, **extra) is None


def test_log_and_off_modes_never_block(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='x'))
    gate.mode('log')
    assert gate.run() is None
    assert 'WOULD-BLOCK' in gate.log.read_text(encoding='utf-8')
    gate.mode('off')
    assert gate.run() is None


def test_same_hash_as_layout_check() -> None:
    script = HOOKS_DIR.parent / 'scripts' / 'layout' / 'layout_check.py'
    source = script.read_text(encoding='utf-8')
    assert 'hashlib.sha256(path.read_bytes()).hexdigest()[:32]' in source
    assert layout_gate.state_dir().replace('\\', '/').endswith('state/layout') \
        or os.environ.get('LAYOUT_STATE')


def test_error_does_not_hide_must_items(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Write', file_path=str(page), content='<p>'))
    gate.report(page, must=['破版'], error='另一個網址打不開')
    assert '破版' in (gate.run() or '')


@pytest.mark.parametrize('code,hit', [
    ('const [a, b] = useState<string>("")', False), ('if (a <b ) return', False),
    ('const f = <T>(x: T) => x', False), ('for (let i = 0; i < n; i++) {}', False),
    ('<Card title="x">', True), ('<br/>', True), ('</div>', True), ('return <p>字</p>', True),
    ('<div\n  id="a"', True)])
def test_markup_versus_typescript(code: str, hit: bool) -> None:
    assert bool(layout_gate.MARKUP_RE.search(code)) is hit


@pytest.mark.parametrize('command,hit', [
    ('python build.py fig.html && git status', True), ('curl -o fig.html https://x.tw', False),
    ('git status; python build.py fig.html', True), ('gh pr view 3 && python b.py fig.html', True),
    ('git checkout main -- fig.html', False)])
def test_only_real_downloads_are_skipped(gate: Gate, command: str, hit: bool) -> None:
    gate.page('fig.html')
    gate.turn(tool('Bash', command=command))
    assert (gate.run('做好了:`fig.html`') is not None) is hit


@pytest.mark.parametrize('reply', ['已輸出 out/fig.html', '看 ./out/fig.html。', '(out/fig.html)'])
def test_plain_relative_path_in_reply(gate: Gate, reply: str) -> None:
    page = gate.page('out/fig.html')
    assert str(page.name) in (gate.run(reply) or '')


def test_artifact_tool_counts_as_sent(gate: Gate) -> None:
    page = gate.page()
    gate.turn(tool('Artifact', file_path=str(page)))
    assert gate.run() is not None


@pytest.mark.parametrize('command,hit', [
    ('curl -s http://localhost:8000/fig.html', True), ('git show HEAD --stat -- fig.html', True),
    ('curl -F file=@fig.html https://x.tw', True), ('curl -sO https://x.tw/myfig.html', True),
    ('curl -o out.json https://x.tw/fig.html', True), ('curl -sLO https://x.tw/fig.html', False),
    ('curl -sSLo "a b/fig.html" https://x.tw', False), ('wget https://x.tw/fig.html', False),
    ('curl -L \\\n  -o fig.html https://x.tw', False),
    ('iwr https://x.tw -OutFile fig.html', False),
    ('git show HEAD:fig.html > fig.html', False), ('git restore fig.html', False),
    ('gh release download v1 -p fig.html', False),
    ('curl -L "https://x.tw/dl?id=1&type=pdf" -o fig.html', False),
    ('Invoke-WebRequest -Uri "https://x.tw/d?a=1&b=2" -OutFile "fig.html"', False),
    ('wget "https://x.tw/a?b=1&c=2" -O fig.html', False),
    ('curl -A "Mozilla/5.0 (Windows NT 10.0; Win64)" -L https://x.tw/a -o fig.html', False),
    ('curl -LO "https://x.tw/fig.html?download=1"', False),
    ('curl -s http://localhost:8000/fig.html -o /tmp/fig.html', True),
    ('wget -qO- http://localhost:8000/fig.html', True),
    ('git restore --staged fig.html', True)])
def test_looking_at_a_page_is_not_downloading_it(gate: Gate, command: str, hit: bool) -> None:
    gate.page('fig.html')
    gate.turn(tool('Bash', command=command))
    assert (gate.run('做好了:`fig.html`') is not None) is hit


@pytest.mark.parametrize('name', [
    '成果/簡報(定稿).pptx', 'report（v2）.docx', 'out/my deck.pptx', '圖 1.svg'])
def test_names_without_backticks_are_found(gate: Gate, name: str) -> None:
    path = gate.page(name)
    assert path.name in (gate.run('檔案做好了,放在%s,請打開看。' % name) or '')


def test_many_mentions_stay_fast(gate: Gate) -> None:
    gate.page('a.html')
    started = time.time()
    gate.run(('說明' * 60 + ' none.html\n') * 200)
    assert time.time() - started < 8


@pytest.mark.parametrize('reply', [
    '參考 https://192.0.2.1/a.html', '看 //192.0.2.2/a.html', '放在 \\\\192.0.2.3\\share\\a.html'])
def test_outside_links_do_not_reach_the_network(tmp_path: Path, reply: str) -> None:
    started = time.time()
    assert layout_gate.mentioned(reply, str(tmp_path)) == []
    assert time.time() - started < 3


def test_long_command_is_fast() -> None:
    command = 'curl -s https://x.tw ' + 'a.html "b c" ' * 2000
    started = time.time()
    assert not layout_gate._downloaded('C:/x/fig.html', [command])
    assert time.time() - started < 3
