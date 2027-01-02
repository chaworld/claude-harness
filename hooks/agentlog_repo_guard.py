"""agentlog_repo_guard.py -- commit/push 前,擋下會把 agent-logs 送進公開 repo 的 git 指令。

對應 CLAUDE.md 第 9 條。由 pitfall_guard.py 的 PreToolUse(Bash|PowerShell)呼叫,本身不掛 hook。

判定順序:
  1. 指令裡有沒有 `git commit` 或 `git push`(含 `git -C <目錄>`、前面的 `cd`、`bash -c "..."`)。
  2. 這次會進 commit 或會被推出去的檔案裡,有沒有路徑含 `agent-logs` 這一層。沒有就放行,不連網路。
  3. 目的地是不是公開 repo:沿用 hooks\\agentlog\\agentlog.py 的 judge_repo_visibility
     (未登入 API、快取、私有清單)。確認是私有才放行,公開或判定不了就擋。
沒有任何 remote 的 repo 可以 commit(沒有公開的對象;之後要推時會再檢查一次)。
第 1、2 步出錯(含 git 超過 3 秒沒回應)一律放行;第 2 步已經確定有 agent-logs 之後,
判定出錯一律當成判定不了。
路徑或分支寫在算不出來的變數、`$(...)` 裡時從嚴:當成整個 repo、所有本機分支。
刪除 agent-logs 檔案的變更不算「帶到」,這樣才移得掉已經放進去的檔。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterator

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = 'agent-logs'
GIT_TIMEOUT = 3
MAX_NEST = 2

HEREDOC = re.compile(r'<<-?[ \t]*([\'"]?)(\w+)\1([^\n]*)\n.*?\n[ \t]*\2(?=\s|\)|"|$)', re.DOTALL)
HERESTRING = re.compile(r'@([\'"])\r?\n.*?\r?\n\1@', re.DOTALL)
# 行尾註解與轉向(2>&1、> 檔、< 檔)不是參數,也不是指令的分隔,要先認出來丟掉
TOKEN = re.compile(r'''(?P<comment>\#[^\n]*)|'''
                   r'''(?P<redir>[\d&*]?>>?(?:&\d|[ \t]*[^\s;|&()]+)?|<[ \t]*[^\s;|&()<]+)'''
                   r'''|(?P<sep>&&|\|\||[;|&()\r\n]+)'''
                   r'''|(?P<word>(?:"(?:\\"|[^"])*"|'[^']*'|[^\s;|&()"'])+)''')
QUOTED = re.compile(r'"((?:\\"|[^"])*)"|\'([^\']*)\'')
ASSIGN = re.compile(r'^\$?(\w+)=(.*)$', re.DOTALL)
VAR = re.compile(r'\$\{?(?:env:)?(\w+)\}?')
MSYS_DRIVE = re.compile(r'^/([A-Za-z])(?:/|$)')
PUSHD_WORDS = frozenset({'pushd', 'push-location'})
POPD_WORDS = frozenset({'popd', 'pop-location'})
CD_WORDS = frozenset({'cd', 'chdir', 'sl', 'set-location'}) | PUSHD_WORDS
SHELL_WORDS = frozenset({'bash', 'sh', 'pwsh', 'powershell', 'cmd'})
SHELL_FLAGS = frozenset({'-c', '-lc', '-command', '/c'})
GIT_VALUE_OPTS = frozenset({'-C', '-c', '--git-dir', '--work-tree', '--namespace'})
COMMIT_VALUE_OPTS = frozenset({'-m', '-F', '-C', '-c', '-t', '--message', '--file', '--author',
                               '--date', '--template', '--trailer', '--fixup', '--squash'})
PUSH_VALUE_OPTS = frozenset({'-o', '--push-option', '--receive-pack', '--exec', '--repo'})
PRINT_WORDS = frozenset({'echo', 'printf', 'write-output', 'write-host'})
NO_DELETED = '--diff-filter=d'
WHOLE_REPO = ':/'
URL_LIKE = re.compile(r'://|^[\w.-]+@[\w.-]+:')
LOCAL_PATH = re.compile(r'file://|[A-Za-z]:[\\/]|[\\/.]')

MSG = ('agentlog-repo-guard(CLAUDE.md 第 9 條):這次 git {action} 會帶到 {files},'
       '而目的地 {target} {verdict}。log 裡有內部決策與專案細節,公開後收不回來。'
       '請先單獨執行 git restore --staged <檔案> 把它們移出這次的變更,或停下來問使用者。'
       '使用者確認可以時,由使用者自己在終端機執行;確定是私有 repo 的,'
       '請使用者加進 agentlog 設定的 private_remote_allowlist。')
VERDICT_TEXT = {'public': '是公開 repo', 'unknown': '判定不了是不是公開'}


def _basename(word: str) -> str:
    """取執行檔名稱:去掉目錄與 .exe,轉小寫。"""
    return re.split(r'[\\/]', word)[-1].lower().removesuffix('.exe')


def _unquote(word: str) -> str:
    """去掉引號,保留內容。"""
    return QUOTED.sub(lambda m: m.group(1) if m.group(1) is not None else m.group(2), word)


def _segments(cmd: str) -> Iterator[list[str]]:
    """把指令切成一段一段的字詞;heredoc 與 here-string 的內文先拿掉。

    小括號會單獨成一段(子 shell 裡換目錄不影響外面);大括號只當分隔。
    """
    text = HERESTRING.sub("''", HEREDOC.sub(r"'' \3\n", cmd))
    text = re.sub(r'[\\`]\r?\n', ' ', text)
    words: list[str] = []
    for m in TOKEN.finditer(text):
        word, sep = m.group('word') or '', m.group('sep') or ''
        opened = word.startswith('{') and '}' not in word
        closed = word.endswith('}') and '{' not in word
        if words and (sep or opened):
            yield words
            words = []
        yield from ([c] for c in sep if c in '()')
        word = word.removeprefix('{') if opened else word
        word = word.removesuffix('}') if closed else word
        if word:
            words.append(word)
        if words and closed:
            yield words
            words = []
    if words:
        yield words


def _expand(word: str, variables: dict[str, str]) -> str:
    """展開 ~、同一條指令裡設過的變數與環境變數,並把 /c/... 換成 C:/...。"""
    known = {**os.environ, **variables}
    text = VAR.sub(lambda m: known.get(m.group(1), m.group(0)), _unquote(word))
    if text == '~' or text.startswith(('~/', '~\\')):
        text = os.path.expanduser('~') + text[1:]
    return MSYS_DRIVE.sub(lambda m: m.group(1).upper() + ':/', text)


def _change_dir(raw: list[str], cwd: str, pushed: list[str], variables: dict[str, str]) -> str:
    """執行 cd、pushd、popd 之後的目錄;pushed 是 pushd 的堆疊。"""
    first = _basename(_unquote(raw[0]))
    if first in POPD_WORDS:
        return pushed.pop() if pushed else cwd
    if first in PUSHD_WORDS:
        pushed.append(cwd)
    targets = [w for w in raw[1:] if not w.startswith('-')]
    return os.path.join(cwd, _expand(targets[0], variables)) if targets else cwd


def git_calls(cmd: str, cwd: str, depth: int = 0) -> Iterator[tuple[str, str, list[str]]]:
    """依序找出指令裡的 git add、mv、commit、push。

    Yields:
        (子指令, 執行目錄, 子指令之後的參數)。
    """
    variables: dict[str, str] = {}
    pushed: list[str] = []
    outer: list[str] = []   # 進小括號之前的目錄
    for raw in _segments(cmd):
        if raw == ['(']:
            outer.append(cwd)
            continue
        if raw == [')']:
            cwd = outer.pop() if outer else cwd
            continue
        assigned = ASSIGN.match(raw[0])
        if assigned and len(raw) == 1:
            variables[assigned.group(1)] = _expand(assigned.group(2), variables)
            continue
        if raw[0].startswith('$') and len(raw) >= 3 and raw[1] == '=':
            variables[raw[0][1:]] = _expand(raw[2], variables)
            continue
        first = _basename(_unquote(raw[0]))
        if first in CD_WORDS or first in POPD_WORDS:
            cwd = _change_dir(raw, cwd, pushed, variables)
            continue
        if first in SHELL_WORDS and depth < MAX_NEST:
            flag = next((i for i, w in enumerate(raw) if w.lower() in SHELL_FLAGS), None)
            if flag is not None:
                yield from git_calls(_unquote(' '.join(raw[flag + 1:])), cwd, depth + 1)
                continue
        yield from _git_in_segment(raw, cwd, variables)


def _git_in_segment(raw: list[str], cwd: str,
                    variables: dict[str, str]) -> Iterator[tuple[str, str, list[str]]]:
    """在一段字詞裡找 git;`time git push` 這種前面有別的字的也算。"""
    start = next((i for i, w in enumerate(raw) if _basename(_unquote(w)) == 'git'), None)
    if start is None or _basename(_unquote(raw[0])) in PRINT_WORDS:
        return
    i = start + 1
    while i < len(raw) and raw[i].startswith('-'):
        if raw[i] == '-C' and i + 1 < len(raw):
            cwd = os.path.join(cwd, _expand(raw[i + 1], variables))
        i += 2 if raw[i] in GIT_VALUE_OPTS else 1
    if i < len(raw) and raw[i] in ('add', 'mv', 'commit', 'push'):
        yield raw[i], cwd, [_expand(w, variables) for w in raw[i + 1:]]


def _git(cwd: str, *args: str) -> str | None:
    """執行唯讀的 git 指令;失敗回 None。"""
    try:
        proc = subprocess.run(['git', '-C', cwd, *args], capture_output=True, timeout=GIT_TIMEOUT,
                              stdin=subprocess.DEVNULL, check=False,
                              env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.decode('utf-8', errors='replace') if proc.returncode == 0 else None


def _log_files(output: str | None) -> list[str]:
    """從以 NUL 分隔的檔名清單挑出 agent-logs 底下的檔。"""
    names = [n.strip('\r\n') for n in (output or '').split('\0')]
    return [n for n in names if LOG_DIR in re.split(r'[\\/]', n.lower())[:-1]]


def _takes_next(word: str, value_opts: frozenset[str]) -> bool:
    """這個選項的值是不是寫在下一個字;`-sm`、`-am` 這種合併寫法也認得。"""
    if word.startswith('--') or len(word) < 2:
        return word in value_opts
    first = next((i for i, c in enumerate(word) if i and f'-{c}' in value_opts), None)
    return first == len(word) - 1


def _unresolved(word: str) -> bool:
    """字裡還有算不出來的變數或指令替換。"""
    return '$' in word or '`' in word


def _pathspecs(words: list[str]) -> list[str]:
    """要交給 git 的路徑;有算不出來的就當成整個 repo。"""
    return [WHOLE_REPO] if any(map(_unresolved, words)) else words


def _positional(args: list[str], value_opts: frozenset[str]) -> list[str]:
    """去掉選項與選項的值,留下位置參數。"""
    out: list[str] = []
    skip = False
    for word in args:
        if skip:
            skip = False
        elif word.startswith('-'):
            skip = _takes_next(word, value_opts)
        elif word:   # heredoc 拿掉內文後會剩一個空字,不是路徑
            out.append(word)
    return out


def _has(args: list[str], letter: str, *long_names: str) -> bool:
    """有沒有這個選項;`-Av` 這種合併寫法也算。"""
    return any(a in long_names or re.fullmatch(rf'-[A-Za-z]*{letter}[A-Za-z]*', a) for a in args)


def add_files(cwd: str, args: list[str]) -> list[str]:
    """這次 git add 會加進去的 agent-logs 檔案;路徑交給 git 自己解析。"""
    if _has(args, 'n', '--dry-run'):
        return []
    specs = _pathspecs(_positional(args, frozenset()))
    tracked_only = _has(args, 'u', '--update')
    if any(a.startswith('--pathspec-from-file') for a in args) or (
            not specs and (tracked_only or _has(args, 'A', '--all'))):
        specs = [WHOLE_REPO]
    if not specs:
        return []
    kinds = ['-m'] if tracked_only else ['-m', '-o']
    if not _has(args, 'f', '--force'):
        kinds.append('--exclude-standard')
    found = _log_files(_git(cwd, 'ls-files', '--full-name', '-z', *kinds, '--', *specs))
    if not found:   # 直接點名 agent-logs,檔案卻還沒有:多半是同一條指令前半段才要產生
        named = [s for s in specs if not s.startswith(':') and _log_files(f'{s}/')]
        return [] if named and _git(cwd, 'ls-files', '--', *named) else named
    gone = _log_files(_git(cwd, 'ls-files', '--full-name', '-z', '-d', '--', *specs))
    return sorted(set(found) - set(gone))


def commit_files(cwd: str, args: list[str]) -> list[str]:
    """這次 commit 會帶到的 agent-logs 檔案;同一條指令先跑的 git add 由 check 另外算。"""
    if '--dry-run' in args:
        return []
    found = _log_files(_git(cwd, 'diff', '--cached', NO_DELETED, '--name-only', '-z'))
    short = [a for a in args if re.fullmatch(r'-[A-Za-z]+', a)]
    if '--all' in args or any('a' in a.split('m')[0] for a in short):
        found += _log_files(_git(cwd, 'diff', NO_DELETED, '--name-only', '-z'))
    specs = _pathspecs(_positional(args, COMMIT_VALUE_OPTS))
    if specs:
        found += _log_files(_git(cwd, 'diff', 'HEAD', NO_DELETED, '--name-only', '-z',
                                 '--', *specs))
    return sorted(set(found))


def push_target(cwd: str, args: list[str]) -> tuple[str, list[str]]:
    """git push 的目的地(remote 名稱或網址)與要推的來源。"""
    words = _positional(args, PUSH_VALUE_OPTS)
    # `git push origin tag v1` 的 tag 是關鍵字,不是分支名稱
    sources = [w.lstrip('+').split(':')[0] for i, w in enumerate(words[1:])
               if not (w == 'tag' and i + 2 < len(words))]
    if words:
        return words[0], sources
    for i, word in enumerate(args):
        if word.startswith('--repo'):
            return word.partition('=')[2] or (args[i + 1:] or ['origin'])[0], sources
    branch = (_git(cwd, 'symbolic-ref', '--short', '-q', 'HEAD') or '').strip()
    for key in (f'branch.{branch}.pushRemote', 'remote.pushDefault', f'branch.{branch}.remote'):
        value = (_git(cwd, 'config', '--get', key) or '').strip()
        if value:
            return value, sources
    return 'origin', sources


def push_files(cwd: str, args: list[str], target: str, sources: list[str]) -> list[str]:
    """還沒推到目的地的 commit 裡動過的 agent-logs 檔案。"""
    if {'--delete', '-d', '--dry-run', '-n'} & set(args):
        return []
    revs = [s for s in sources if s]
    if any(a in ('--all', '--branches', '--mirror') for a in args):
        revs.append('--branches')
    if '--tags' in args or '--mirror' in args:
        revs.append('--tags')
    if not revs:
        if sources:   # 只有 `:分支` 這種刪除遠端分支的寫法
            return []
        revs = ['HEAD']
    known = [] if URL_LIKE.search(target) else ['--not', f'--remotes={target}']
    # -m:合併 commit 也要列出檔案
    log = ('log', '-m', NO_DELETED, '--name-only', '--format=', '-z')
    out = None if any(map(_unresolved, revs)) else _git(cwd, *log, *revs, *known, '--')
    if out is None:   # 認不出要推哪個分支:從嚴,看所有本機分支與標籤
        out = _git(cwd, *log, 'HEAD', '--branches', '--tags', *known, '--')
    return sorted(set(_log_files(out)))


def normalize_remote(url: str) -> str:
    """把 remote 網址換成 host/owner/repo,帳密一律拿掉。"""
    text = re.sub(r'^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]+@)?', '', url.strip())
    text = re.sub(r'^[^@/:]+@', '', text)
    return re.sub(r'^([^/:]+):(?!\d+/)', r'\1/', text).removesuffix('/').removesuffix('.git')


def judge(remote: str) -> str:
    """回傳 private、public 或 unknown;任何例外都是 unknown。"""
    try:
        sys.path.insert(0, os.path.join(HERE, 'agentlog'))
        import agentlog  # noqa: PLC0415 -- 只有真的帶到 agent-logs 才付載入成本
        return agentlog.judge_repo_visibility(remote, agentlog.load_config(None),
                                              write_cache=True)[0]
    except Exception:  # noqa: BLE001 -- 已確定有 agent-logs,判定出錯就當成判定不了
        return 'unknown'


def _message(action: str, files: list[str], remotes: list[str]) -> str | None:
    """逐一判定目的地;全部確認私有回 None。"""
    for url in remotes:
        remote = normalize_remote(url)
        verdict = judge(remote)
        if verdict != 'private':
            shown = '、'.join(files[:3]) + (f' 等 {len(files)} 個檔案' if len(files) > 3 else '')
            return MSG.format(action=action, files=shown, target=remote,
                              verdict=VERDICT_TEXT.get(verdict, VERDICT_TEXT['unknown']))
    return None


def _remote_urls(cwd: str, names: list[str]) -> list[str]:
    """remote 名稱換成推送網址;本來就是網址的原樣保留,本機路徑不會公開所以拿掉。"""
    urls: list[str] = []
    for name in names:
        out = None
        if not URL_LIKE.search(name):
            out = _git(cwd, 'remote', 'get-url', '--push', '--all', name)
        urls += out.splitlines() if out else [name]
    return [u for u in urls if not LOCAL_PATH.match(u)]


def push_leak(where: str, args: list[str]) -> str | None:
    """檢查一次 git push;remote 是算不出來的變數時,逐一檢查這個 repo 的每個 remote。"""
    target, sources = push_target(where, args)
    names = [target]
    if _unresolved(target):
        names = (_git(where, 'remote') or '').split() or names
    for name in names:
        files = push_files(where, args, name, sources)
        message = _message('push', files, _remote_urls(where, [name])) if files else None
        if message:
            return message
    return None


def moved_files(args: list[str]) -> list[str]:
    """git mv 的目的地在 agent-logs 底下時,回傳那個目的地。"""
    words = _positional(args, frozenset())
    return words[-1:] if len(words) > 1 and _log_files(f'{words[-1]}/') else []


def check(cmd: str, cwd: str) -> str | None:
    """檢查一條 shell 指令。

    Args:
        cmd: 指令全文。
        cwd: 執行目錄。

    Returns:
        要擋下時的訊息;放行回 None。
    """
    if 'git' not in cmd or not re.search(r'\b(?:commit|push)\b', cmd):
        return None
    added: dict[str | None, set[str]] = {}   # repo 最上層目錄 -> 這條指令先 add 的檔
    for action, where, args in git_calls(cmd, cwd):
        if action in ('add', 'mv'):
            files = add_files(where, args) if action == 'add' else moved_files(args)
            if files:
                top = _git(where, 'rev-parse', '--show-toplevel')
                added.setdefault(top, set()).update(files)
            continue
        if action == 'push':
            message = push_leak(where, args)
        else:
            files = commit_files(where, args)
            if added and '--dry-run' not in args:
                top = _git(where, 'rev-parse', '--show-toplevel')
                files = sorted({*files, *added.get(top, set())})
            names = (_git(where, 'remote') or '').split() if files else []
            message = _message(action, files, _remote_urls(where, names))
        if message:
            return message
    return None
