"""agentlog_repo_guard.py 的測試:真的建暫存 git repo,只有「查 repo 公不公開」用假的回答。

用法:python -X utf8 -m pytest test_agentlog_repo_guard.py -q
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOOKS))
import agentlog_repo_guard as guard  # noqa: E402

PUBLIC = 'https://github.com/someone/open.git'
PRIVATE = 'https://github.com/someone/secret.git'
UNKNOWN = 'https://git.example.com/a/b.git'
LOG = 'agent-logs/onedream/2026-12-28.md'
ANSWERS = {'github.com/someone/open': 'public', 'github.com/someone/secret': 'private'}


def git(repo: Path, *args: str) -> str:
    """在暫存 repo 跑 git;失敗就讓測試失敗。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    done = subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t',
                           '-c', 'commit.gpgsign=false', *args],
                          capture_output=True, text=True, encoding='utf-8', check=True, env=env)
    return done.stdout


def write(repo: Path, name: str, text: str = 'x\n') -> None:
    """建檔,順便建上層目錄。"""
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """把公開判定換成假的,並記下問過哪些 repo。"""
    calls: list[str] = []

    def fake(remote: str) -> str:
        calls.append(remote)
        return ANSWERS.get(remote, 'unknown')

    monkeypatch.setattr(guard, 'judge', fake)
    return calls


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """有一個 commit、還沒設 remote 的 repo,路徑含中文與空白。"""
    root = tmp_path / '專案 一'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    write(root, 'README.md')
    git(root, 'add', 'README.md')
    git(root, 'commit', '-q', '-m', 'init')
    return root


def with_remote(repo: Path, url: str) -> Path:
    """設 origin,並讓目前的 HEAD 看起來已經推過。"""
    git(repo, 'remote', 'add', 'origin', url)
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    return repo


def stage_log(repo: Path) -> None:
    """把一個 agent-logs 檔加進暫存區。"""
    write(repo, LOG)
    git(repo, 'add', LOG)


@pytest.mark.parametrize(('url', 'word'), [(PUBLIC, '是公開 repo'), (UNKNOWN, '判定不了')])
def test_commit_blocked(repo: Path, asked: list[str], url: str, word: str) -> None:
    stage_log(with_remote(repo, url))
    message = guard.check('git commit -m "x"', str(repo))
    assert message and word in message and LOG in message


def test_commit_private_allowed(repo: Path, asked: list[str]) -> None:
    stage_log(with_remote(repo, PRIVATE))
    assert guard.check('git commit -m "x"', str(repo)) is None
    assert asked == ['github.com/someone/secret']


def test_commit_without_remote_allowed(repo: Path, asked: list[str]) -> None:
    stage_log(repo)
    assert guard.check('git commit -m "x"', str(repo)) is None


def test_commit_checks_every_remote(repo: Path, asked: list[str]) -> None:
    git(with_remote(repo, PRIVATE), 'remote', 'add', 'mirror', PUBLIC)
    stage_log(repo)
    assert guard.check('git commit -m "x"', str(repo))


def test_no_agent_logs_never_asks(repo: Path, asked: list[str]) -> None:
    write(with_remote(repo, PUBLIC), 'src/agent-logs.py')
    write(repo, 'docs/my-agent-logs/a.md')
    git(repo, 'add', '.')
    for cmd in ('git commit -m "agent-logs 說明"', 'git push',
                'git add -A && git commit -am x && git push'):
        assert guard.check(cmd, str(repo)) is None
    assert asked == []


@pytest.mark.parametrize('cmd', [
    'git add -A && git commit -m x',
    'git add . ; git commit -m x',
    'git add agent-logs/onedream && git commit -m x',
    "git add -A\ngit commit -m \"$(cat <<'EOF'\n標題 'a\n\ngit 說明\nEOF\n)\"",
    "git add -A; git commit -m @'\n標題 \"a\n'@",
    'git add --all && git commit -qm x && git push',
])
def test_added_in_same_command(repo: Path, asked: list[str], cmd: str) -> None:
    write(with_remote(repo, PUBLIC), LOG)
    assert guard.check(cmd, str(repo))


DEEP = 'docs/agent-logs/a.md'


@pytest.mark.parametrize('cmd', [
    'git add docs && git commit -m x', 'git add docs/ && git commit -m x',
    'git add "docs/*.md" && git commit -m x', 'git add $FILES && git commit -m x',
    'git add $(git diff --name-only) && git commit -m x', 'git add `cat list` && git commit -m x',
    'cd docs && git add . && cd .. && git commit -m x', 'git add -v docs ; git commit -sm x',
    'git add --pathspec-from-file=list && git commit -m x',
    'git add "docs\\agent-logs" ; git commit -m x',
    'git add -Av && git commit -m x', 'git add -vA; git commit -m x; git push',
    "# don't\ngit add docs && git commit -m x\n# won't",
    'git add docs; if ($?) { git commit -m x }',
    'cp a.md new/agent-logs/ && git add new/agent-logs/ && git commit -m x',
    'git mv README.md docs/agent-logs/b.md && git commit -m x',
])
def test_added_by_parent_directory(repo: Path, asked: list[str], cmd: str) -> None:
    write(with_remote(repo, PUBLIC), DEEP)
    assert guard.check(cmd, str(repo))


@pytest.mark.parametrize('cmd', [
    "git add . ':!docs/agent-logs' && git commit -m x", 'git add -u && git commit -m x',
    'git add src && git commit -m "docs/agent-logs"', 'git add -n . && git commit -m x',
])
def test_add_that_skips_logs(repo: Path, asked: list[str], cmd: str) -> None:
    write(with_remote(repo, PUBLIC), DEEP)
    write(repo, 'src/a.py')
    assert guard.check(cmd, str(repo)) is None


def test_ignored_log_needs_force(repo: Path, asked: list[str]) -> None:
    write(with_remote(repo, PUBLIC), DEEP)
    write(repo, '.gitignore', 'agent-logs/\n')
    assert guard.check('git add . && git commit -m x', str(repo)) is None
    assert guard.check('git add -f docs && git commit -m x', str(repo))
    assert guard.check('git add -fA && git commit -m x', str(repo))


def test_adding_other_files_is_fine(repo: Path, asked: list[str]) -> None:
    write(with_remote(repo, PUBLIC), LOG)
    write(repo, 'a.py')
    assert guard.check('git add a.py && git commit -m x', str(repo)) is None


@pytest.mark.parametrize('cmd', ['git commit -am x', 'git commit --all -m x',
                                 f'git commit -m x {LOG}', 'git commit -m x -- agent-logs',
                                 'git commit agent-logs/onedream -m x', 'git commit . -m x',
                                 'git commit -m x "$FILE"'])
def test_tracked_log_modified(repo: Path, asked: list[str], cmd: str) -> None:
    stage_log(repo)
    git(repo, 'commit', '-q', '-m', 'old log')
    write(with_remote(repo, PUBLIC), LOG, 'changed\n')
    assert guard.check(cmd, str(repo))
    for harmless in ('git commit -m "am agent-logs"', 'git commit -sm "agent-logs"',
                     'git commit -qm agent-logs', 'git commit README.md -m x',
                     'git commit --dry-run -am x', 'echo git commit -am x',
                     "git add README.md && git commit -q -F - <<'EOF'\n標題\nEOF\n",
                     "git commit -m @'\n標題\n'@"):
        assert guard.check(harmless, str(repo)) is None, harmless


@pytest.mark.parametrize('cmd', ['git commit -m x', 'git commit -am x', 'git push',
                                 'git add -A && git commit -m x'])
def test_removing_published_log_allowed(repo: Path, asked: list[str], cmd: str) -> None:
    stage_log(repo)
    git(repo, 'commit', '-q', '-m', 'old log')
    with_remote(repo, PUBLIC)
    if cmd.startswith('git add'):
        (repo / LOG).unlink()
    else:
        git(repo, 'rm', '-q', '--cached', LOG)
        write(repo, '.gitignore', 'agent-logs/\n')
    if cmd == 'git push':
        git(repo, 'commit', '-q', '-m', 'untrack')
    assert guard.check(cmd, str(repo)) is None


@pytest.mark.parametrize('cmd', [
    'git push', 'git push origin main', 'git push -u origin HEAD', 'git push origin main:release',
    'git push --all', 'git push --force-with-lease origin +main',
    'timeout 60 git push 2>&1 | tail -3', 'git push 2>&1', 'git push > out.log 2>&1; echo $?',
    'git push origin main 2>/dev/null', 'git push *> $null',
    'git -c http.sslVerify=true push', 'bash -c "git push origin main"',
    'pwsh -NoProfile -Command "git push"', f'git push {PUBLIC} main',
    'git push origin $(git branch --show-current)', 'git push origin "$BRANCH"',
    'git push origin `git branch --show-current`', 'B=$(git branch) && git push origin "$B"',
    'git push origin tag v1', "git push origin 'refs/heads/*:refs/heads/*'",
    'git push --repo=origin', 'git push --repo origin',
])
def test_push_blocked(repo: Path, asked: list[str], cmd: str) -> None:
    stage_log(with_remote(repo, PUBLIC))
    git(repo, 'commit', '-q', '-m', 'log')
    git(repo, 'tag', 'v1')
    assert guard.check(cmd, str(repo))
    assert set(asked) == {'github.com/someone/open'}   # 目的地也要認對,不能只看有沒有擋


def test_push_only_looks_at_unpushed(repo: Path, asked: list[str]) -> None:
    stage_log(repo)
    git(repo, 'commit', '-q', '-m', 'log')
    with_remote(repo, PUBLIC)
    write(repo, 'b.py')
    git(repo, 'add', 'b.py')
    git(repo, 'commit', '-q', '-m', 'code')
    assert guard.check('git push', str(repo)) is None


def test_push_log_removed_later_still_blocked(repo: Path, asked: list[str]) -> None:
    stage_log(with_remote(repo, PUBLIC))
    git(repo, 'commit', '-q', '-m', 'log')
    git(repo, 'rm', '-q', LOG)
    git(repo, 'commit', '-q', '-m', 'remove')
    assert guard.check('git push', str(repo))


def test_push_uses_named_remote(repo: Path, asked: list[str]) -> None:
    git(with_remote(repo, PRIVATE), 'remote', 'add', 'pub', PUBLIC)
    stage_log(repo)
    git(repo, 'commit', '-q', '-m', 'log')
    assert guard.check('git push', str(repo)) is None
    assert guard.check('git push pub main', str(repo))
    git(repo, 'config', 'branch.main.pushRemote', 'pub')
    assert guard.check('git push', str(repo))


def test_push_delete_branch_allowed(repo: Path, asked: list[str]) -> None:
    stage_log(with_remote(repo, PUBLIC))
    git(repo, 'commit', '-q', '-m', 'log')
    assert guard.check('git push origin --delete old', str(repo)) is None
    assert guard.check('git push origin :old', str(repo)) is None
    assert guard.check('git push --dry-run', str(repo)) is None
    assert guard.check('echo git push', str(repo)) is None


@pytest.mark.parametrize('cmd', [
    'git push # 推上去', 'git push  # done', 'git commit -m x; if ($?) { git push }',
    'if ($?) {git push}', 'git push $REMOTE main', '(cd ../other && git pull); git push',
    'pushd ../other; popd; git push', 'git push origin main  # don\'t force',
    '(cd ../other && git status) && git commit --allow-empty -m "x # y"',
])
def test_already_pushed_history_is_fine(repo: Path, asked: list[str], cmd: str) -> None:
    stage_log(repo)
    git(repo, 'commit', '-q', '-m', 'log')
    with_remote(repo, PUBLIC)
    other = repo.parent / 'other'
    other.mkdir()
    git(other, 'init', '-q', '-b', 'main')
    stage_log(with_remote_url_only(other))
    git(other, '-c', 'user.name=t', 'commit', '-q', '-m', 'log')
    assert guard.check(cmd, str(repo)) is None
    assert guard.check('cd ../other && git push', str(repo))


def with_remote_url_only(repo: Path) -> Path:
    """只設 origin 網址,當作什麼都還沒推過。"""
    git(repo, 'remote', 'add', 'origin', PUBLIC)
    return repo


def test_push_to_local_path_allowed(repo: Path, asked: list[str], tmp_path: Path) -> None:
    stage_log(with_remote(repo, str(tmp_path / 'backup.git')))
    assert guard.check('git commit -m x', str(repo)) is None
    git(repo, 'commit', '-q', '-m', 'log')
    assert guard.check('git push', str(repo)) is None
    assert guard.check('git push ../backup.git main', str(repo)) is None
    git(repo, 'remote', 'add', 'pub', PUBLIC)
    assert guard.check('git push $REMOTE main', str(repo))


def test_directory_switching(repo: Path, asked: list[str], tmp_path: Path) -> None:
    stage_log(with_remote(repo, PUBLIC))
    full = str(repo)
    slashed = full.replace('\\', '/')
    forms = [f'cd "{full}" && git commit -m x', f'git -C "{slashed}" commit -m x',
             f'Set-Location "{full}"; git commit -m x',
             f"R='{slashed}'; cd \"$R\" && git commit -m x",
             f'$r = "{full}"; git -C $r commit -m x', 'cd "專案 一"; git commit -m x']
    if full[1:2] == ':':
        forms.append(f'cd "/{full[0].lower()}{slashed[2:]}" && git commit -m x')
    for cmd in forms:
        assert guard.check(cmd, str(tmp_path)), cmd


def test_broken_input_allowed(tmp_path: Path, asked: list[str]) -> None:
    for cmd in ('git commit -m "沒收尾', 'git push', 'cd /不存在 && git push', 'git', '', 'echo commit'):
        assert guard.check(cmd, str(tmp_path)) is None


@pytest.mark.parametrize(('url', 'expected'), [
    ('https://user:tok@github.com/a/b.git', 'github.com/a/b'),
    ('git@github.com:a/b.git', 'github.com/a/b'),
    ('ssh://git@gitlab.com/a/b/c.git', 'gitlab.com/a/b/c'),
    ('http://host:3000/a/b', 'host:3000/a/b'),
])
def test_normalize_remote(url: str, expected: str) -> None:
    assert guard.normalize_remote(url) == expected


def run_hook(repo: Path, cmd: str, tmp_path: Path,
             allow: list[str]) -> subprocess.CompletedProcess[bytes]:
    """用正式的呼叫方式(-S)實跑 pitfall_guard;不連網路、設定檔與紀錄都放暫存區。"""
    config = tmp_path / 'agentlog.json'
    config.write_text(json.dumps({'state_dir': str(tmp_path / 'state'),
                                  'private_remote_allowlist': allow}), encoding='utf-8')
    env = {**os.environ, 'AGENTLOG_NO_NETWORK': '1', 'AGENTLOG_CONFIG': str(config),
           'PITFALL_GUARD_HITS_LOG': str(tmp_path / 'hits.jsonl')}
    payload = {'tool_name': 'Bash', 'cwd': str(repo), 'session_id': 't',
               'tool_input': {'command': cmd}}
    hook = str(HOOKS / 'pitfall_guard.py')
    return subprocess.run([sys.executable, '-S', '-X', 'utf8', hook, 'pre'],
                          input=json.dumps(payload, ensure_ascii=False).encode(),
                          capture_output=True, env=env, timeout=30, check=False)


def test_end_to_end(repo: Path, tmp_path: Path) -> None:
    stage_log(with_remote(repo, PRIVATE))
    blocked = run_hook(repo, 'git commit -m x', tmp_path, [])
    assert blocked.returncode == 2 and '判定不了' in blocked.stderr.decode()
    allowed = run_hook(repo, 'git commit -m x', tmp_path, ['github.com/someone/'])
    assert (allowed.returncode, allowed.stdout, allowed.stderr) == (0, b'', b'')
