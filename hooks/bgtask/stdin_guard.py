"""stdin_guard.py -- PreToolUse(Bash) hook: block commands that hang forever waiting on stdin.

Why (41-lessons L313/L315;
design: C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-02-bg-task-watch.md):
  The Bash tool normally runs `eval '<cmd>' < /dev/null`.  When the command text contains `<<` or
  a whitespace-preceded `<`, it does NOT attach </dev/null, and stdin becomes a pipe that never
  closes.  A stdin reader with no input source then blocks forever; msys kill/timeout can't stop it.

Rule (design §A): only commands that lose </dev/null are checked; only readers with evidence are
  listed (cat/tac: L313; python/py/node with no script or `-`: same shape).  Exit 2 + stderr when
  found.
Fast path: LOSES_DEVNULL needs a `<`; a payload without one (raw or \\u00xx-escaped) exits before
  json/re/shlex are imported.
Fail-open: any exception -> exit 0.  Standard library only (runs before every Bash call).
"""
import sys

_RAW = None
if __name__ == '__main__':
    _RAW = sys.stdin.buffer.read()
    if b'<' not in _RAW and b'\\u00' not in _RAW:
        sys.exit(0)

import json  # noqa: E402
import re  # noqa: E402
import shlex  # noqa: E402
from collections.abc import Iterator  # noqa: E402

LOSES_DEVNULL = re.compile(r"<<|(^|\s)<")
HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
SEPARATORS = {';', ';;', '&&', '||', '|', '|&', '&', '(', ')', '{', '}', '\n', '`', '$'}
KEYWORDS = {'if', 'then', 'else', 'elif', 'fi', 'do', 'done', 'while', 'until', 'for', 'case',
            'esac', '!'}
PREFIXES = {'sudo', 'env', 'time', 'nohup', 'command', 'exec', 'nice', 'stdbuf', 'timeout'}
CAT_LIKE = {'cat', 'tac'}
INTERPRETERS = {'python', 'python3', 'py', 'pythonw', 'node'}
NO_STDIN_FLAGS = {'-c', '-m', '-e', '-p', '-V', '-VV', '--version', '-h', '--help'}
VALUE_FLAGS = {'-X', '-W', '-r'}
ASSIGNMENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')


def strip_heredoc_bodies(cmd: str) -> str:
    """Drop heredoc body lines (design §A step 2); an unterminated heredoc drops the rest."""
    kept, pending = [], []
    for line in cmd.split('\n'):
        if pending:
            delim, dash = pending[0]
            probe = line.lstrip('\t') if dash else line
            if probe.strip() == delim:
                pending.pop(0)
            continue
        kept.append(line)
        for m in HEREDOC.finditer(line):
            if m.start() > 0 and line[m.start() - 1] == '<':
                continue  # here-string `<<<`
            pending.append((m.group(3), m.group(1) == '-'))
    return '\n'.join(kept)


def tokenize(text: str) -> list[str]:
    """shlex tokens; `$` + `(` becomes a separator, `$NAME` / `${NAME}` re-joined into one word."""
    lx = shlex.shlex(text, posix=True, punctuation_chars=';&|()<>')
    lx.whitespace = ' \t\r'
    raw = list(lx)
    out, i = [], 0
    while i < len(raw):
        tok = raw[i]
        if tok == '$' and i + 1 < len(raw):
            nxt = raw[i + 1]
            if nxt == '(':
                out.append('$')  # command substitution: separator
                i += 1
                continue
            if nxt == '{':
                j = i + 2
                while j < len(raw) and raw[j] != '}':
                    j += 1
                out.append('$' + ''.join(raw[i + 1:j + 1]))
                i = j + 1
                continue
            if nxt not in SEPARATORS and not nxt.startswith(('<', '>')):
                out.append('$' + nxt)
                i += 2
                continue
        out.append(tok)
        i += 1
    return out


def simple_commands(tokens: list[str]) -> Iterator[tuple[list[str], bool]]:
    """Yield (words, piped_in) per simple command (design §A step 4)."""
    words, prev_sep = [], None
    for tok in tokens + [';']:
        if tok in SEPARATORS:
            if words:
                yield words, prev_sep in ('|', '|&')
            words, prev_sep = [], tok
            continue
        if not words and tok in KEYWORDS:
            continue
        words.append(tok)


def orphan_reason(words: list[str], piped_in: bool) -> str | None:
    """Return the reader name if this simple command reads stdin with no source, else None."""
    if piped_in or any(w.startswith('<') for w in words):
        return None
    clean, skip_next = [], False
    for w in words:
        if skip_next:
            skip_next = False
            continue
        if w.startswith('>') or w.startswith('&>'):
            skip_next = True
            if clean and clean[-1].isdigit():
                clean.pop()
            continue
        clean.append(w)
    while clean and (ASSIGNMENT.match(clean[0]) or clean[0] in PREFIXES):
        head = clean.pop(0)
        if head == 'timeout':
            while clean and clean[0].startswith('-'):
                clean.pop(0)
            if clean:
                clean.pop(0)  # duration
    if not clean:
        return None
    name = clean[0].replace('\\', '/').rsplit('/', 1)[-1].lower()
    if name.endswith('.exe'):
        name = name[:-4]
    args = clean[1:]
    if name in CAT_LIKE:
        operands = [a for a in args if a == '-' or not a.startswith('-')]
        return name if (not operands or '-' in operands) else None
    if name in INTERPRETERS:
        it = iter(args)
        for a in it:
            if a in NO_STDIN_FLAGS:
                return None
            if a in VALUE_FLAGS:
                next(it, None)
                continue
            if a.startswith('-') and a != '-':
                continue
            return name if a == '-' else None
        return name
    return None


def find_orphans(cmd: str) -> list[tuple[str, str]]:
    """Return list of (reader, snippet) for orphan stdin readers; [] when </dev/null is kept."""
    if not LOSES_DEVNULL.search(cmd):
        return []
    try:
        tokens = tokenize(strip_heredoc_bodies(cmd))
    except ValueError:
        return []
    hits = []
    for words, piped_in in simple_commands(tokens):
        reader = orphan_reason(words, piped_in)
        if reader:
            hits.append((reader, ' '.join(words)[:120]))
    return hits


def build_message(hits: list[tuple[str, str]]) -> str:
    """組出擋下指令時顯示給 Claude 的訊息。"""
    lines = ['[stdin-guard] 這個 Bash 指令會永遠卡住,已擋下(41-lessons L313/L315):']
    for reader, snippet in hits:
        lines.append(f'  - `{snippet}`:{reader} 會讀 stdin,但沒有輸入來源')
    lines.append('原因:指令裡有 `<<`(heredoc/here-string)或空白後接 `<` 時,Bash 工具不會幫你接 </dev/null,'
                 'stdin 是永不關閉的 pipe;msys 的 kill/timeout 也殺不掉,轉背景後完成通知永遠不會來。')
    lines.append('修法:給它輸入來源(heredoc、`< 檔案`、管線),或刪掉這段殘句;真的不需要輸入就在該段尾端加 `</dev/null`。'
                 '要寫檔優先用 Write 工具。')
    return '\n'.join(lines)


def main() -> int:
    """hook 進入點;任何例外都回傳 0(fail-open)。"""
    try:
        data = sys.stdin.buffer.read() if _RAW is None else _RAW
        raw = data.decode('utf-8', errors='replace')
        if not raw.strip():
            return 0
        payload = json.loads(raw)
        if payload.get('tool_name') not in (None, 'Bash'):
            return 0
        cmd = (payload.get('tool_input') or {}).get('command')
        if not isinstance(cmd, str):
            return 0
        hits = find_orphans(cmd)
        if not hits:
            return 0
        sys.stderr.buffer.write((build_message(hits) + '\n').encode('utf-8'))
        sys.stderr.buffer.flush()
        _log_deny(payload, hits)
        return 2
    except Exception:
        return 0


def _log_deny(payload: dict, hits: list[tuple[str, str]]) -> None:
    try:
        import os
        import time
        path = os.environ.get('BGWATCH_LOG') or r'C:\Users\USER\.claude\logs\bgtask.jsonl'
        rec = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'event': 'guard_deny',
               'session': payload.get('session_id'), 'hits': [h[1] for h in hits]}
        if os.path.exists(path) and os.path.getsize(path) > 512 * 1024:
            os.replace(path, path + '.1')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except Exception:  # noqa: BLE001 -- log 寫入失敗不影響 hook(hook 必須 fail-open)
        pass


if __name__ == '__main__':
    sys.exit(main())
