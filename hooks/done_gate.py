"""done_gate.py -- 完成閘(Stop hook)。

設計:docs\\designs\\2026-12-03-ai-repo-七原則改造.md(D5、D6、D7)。
本回合(最後一個真使用者訊息之後)若 Edit/Write/NotebookEdit 過「有專屬測試的檔」
(相對契約根的路徑符合 .claude\\quality.json 任一條目的 when),而且該檔最後一次改動之後
沒跑過涵蓋它的 quality-gate.ps1、hx test/full 或專屬測試,也沒派 verifier,就視為違規。
逐檔判斷:後來改了別的檔,不會讓先前驗過的檔變成沒驗。
模式由同目錄 done_gate.json 的 mode 決定:log 只記一行,block 擋下 Stop(最多 MAX_BLOCKS 次)。
回合切分與 when 比對自帶實作,與 scripts\\health\\loop_telemetry.py、
scripts\\quality-gate.ps1 的語意由 tests\\test_done_gate.py 對照;hook 不 import scripts\\。
只用標準庫。
"""
import datetime
import json
import os
import posixpath
import re
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field

MAX_BLOCKS = 2
GATE_NAME = 'quality-gate.ps1'
# 前一字元不可是英數、底線、連字號:避免 test-quality-gate.ps1 被當成跑過關卡
GATE_RE = re.compile(r'(?<![A-Za-z0-9_-])quality-gate\.ps1', re.IGNORECASE)
# 一段指令:引號裡的分隔符號不切;接行(行尾的 \ 或 `)先併成一行
PART_RE = re.compile(r'(?:"[^"\n]*"|\'[^\'\n]*\'|[^;|&\n])+')
JOIN_RE = re.compile(r'[\\`]\r?\n')
REDIR_RE = re.compile(r'[\d*]?>|[)}]')  # 轉向或括號結尾,之後的不是參數
WORD_RE = re.compile(r'"[^"]*"|\'[^\']*\'|[^\s"\']+')
CHANGED_RE = re.compile(r'\s-Changed\s+(.+?)(?=\s-[A-Za-z]|$)', re.IGNORECASE)
CD_RE = re.compile(
    r'[\s({]*(?:cd|pushd|Set-Location)\s+(?:/d\s+)?("[^"]*"|\'[^\']*\'|[^\s"\']+)\s*$',
    re.IGNORECASE)
# 真的在執行 hx(不是 echo 或字串裡提到):開頭只能是 time、timeout、&、直譯器與它的選項
HX_RE = re.compile(
    r'[\s({&]*(?:\w+=\S*\s+)*(?:time\s+)?(?:timeout\s+\S+\s+)?'
    r'(?:(?:"[^"]*python[\w.]*"|\'[^\']*python[\w.]*\'|[^\s"\']*python[\w.]*)\s+'
    r'(?:-X\s+\S+\s+|-\w+\s+)*)?'
    r'("(?:[^"]*[\\/])?hx\.(?:cmd|py)"|\'(?:[^\']*[\\/])?hx\.(?:cmd|py)\''
    r'|(?:[^\s"\']*[\\/])?hx\.(?:cmd|py))(?=\s)(.*)', re.IGNORECASE)
AGENT_TOOLS = ('Agent', 'Task')
VERIFIER_TYPE = 'verifier'
EDIT_TOOLS = {'Edit': 'file_path', 'Write': 'file_path', 'NotebookEdit': 'notebook_path'}
SHELL_TOOLS = ('Bash', 'PowerShell')
ISOLATED_CWD_RE = re.compile('eval-cwd|bench-runs|-scratchpad-', re.IGNORECASE)
MAX_LISTED = 5
CHUNK_BYTES = 1 << 20

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
CLAUDE_ROOT = os.path.dirname(HOOKS_DIR)

# 一個回合裡的工具呼叫:(工具名, tool_input)
Event = tuple[str, dict]
Entry = tuple[str, list[str]]  # (契約條目的 command, 它的 when 樣式)
ContractCache = dict[str, 'tuple[str, list[Entry]] | None']


@dataclass
class Verdict:
    """單一回合的判定結果。

    Attributes:
        files: 本回合改過、且有專屬測試的檔(絕對路徑,依首次出現順序、不分大小寫去重)。
        roots: files 各自的契約根(與 files 同序)。
        pending_files: 逐檔看最後一次改動之後,沒跑過涵蓋它的關卡、沒派 verifier(規則 A)、
            也沒跑專屬測試(規則 B)的檔;空表示放行。
        pending_roots: pending_files 各自的契約根(與 pending_files 同序)。
        violation: pending_files 不為空時為 True。
        later_shell: 最後一次這類改檔之後的 Bash/PowerShell 指令(原文)。
    """

    files: list[str] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)
    pending_files: list[str] = field(default_factory=list)
    pending_roots: list[str] = field(default_factory=list)
    violation: bool = False
    later_shell: list[str] = field(default_factory=list)


def _content_of(obj: dict) -> object:
    """取 transcript 一行的 message.content;結構不符回 None。"""
    message = obj.get('message')
    return message.get('content') if isinstance(message, dict) else None


def _is_injected(obj: dict) -> bool:
    """是否為系統注入的 user 行(與 loop_telemetry.is_injected 同一判準)。"""
    if obj.get('isMeta') is True:
        return True
    origin = obj.get('origin')
    if isinstance(origin, dict) and origin.get('kind'):
        return origin['kind'] != 'human'
    content = _content_of(obj)
    texts: list[str] = []
    all_text = True
    if isinstance(content, str):
        texts = [content]
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'text':
                texts.append(str(block.get('text', '')))
            else:
                all_text = False
    if not texts:
        return False
    if texts[0].startswith('<task-notification>') or texts[0].startswith(
            'Another Claude session sent a message'):
        return True
    return all_text and all(t.startswith('<system-reminder>') for t in texts)


def _is_real_user(obj: dict) -> bool:
    """是否為真使用者訊息(與 loop_telemetry.is_real_user 同一判準)。"""
    if obj.get('type') != 'user' or obj.get('isSidechain') is True or _is_injected(obj):
        return False
    content = _content_of(obj)
    if isinstance(content, str):
        return True
    if not isinstance(content, list):
        return False
    types = {b.get('type') for b in content if isinstance(b, dict)}
    return 'text' in types and 'tool_result' not in types


def classify_line(raw: bytes) -> 'tuple[str, object] | None':
    """判斷 transcript 的一行是回合起點還是工具呼叫;其他行回 None。

    先用位元組子字串濾掉絕大多數行,只對可能相關的行做 JSON 解析(transcript 可達數十 MB)。
    tool_result 行的結構鍵是未跳脫的 "type":"tool_result",真使用者文字裡的同字串會被跳脫,
    所以含該字串的行一定不是真使用者訊息,可以直接略過。

    Args:
        raw: 一行原始位元組(不含換行)。

    Returns:
        ('user', 時間戳字串或 None):真使用者訊息;
        ('tools', [Event, ...]):主 transcript 的 assistant 工具呼叫;其他回 None。
    """
    if b'"type":"user"' in raw and b'"type":"tool_result"' not in raw:
        try:
            obj = json.loads(raw)
        except ValueError:
            return None
        if isinstance(obj, dict) and _is_real_user(obj):
            ts = obj.get('timestamp')
            return ('user', ts if isinstance(ts, str) else None)
        return None
    if b'"type":"tool_use"' in raw and b'"type":"assistant"' in raw:
        try:
            obj = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(obj, dict) or obj.get('type') != 'assistant':
            return None
        if obj.get('isSidechain') is True:
            return None
        content = _content_of(obj)
        if not isinstance(content, list):
            return None
        events: list[Event] = []
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'tool_use':
                tool_input = block.get('input')
                events.append((str(block.get('name', '')),
                               tool_input if isinstance(tool_input, dict) else {}))
        return ('tools', events) if events else None
    return None


def _reverse_lines(path: str) -> Iterator[bytes]:
    """由檔尾往前逐行產出(位元組),不把整檔讀進記憶體。"""
    with open(path, 'rb') as handle:
        handle.seek(0, 2)
        pos = handle.tell()
        carry = b''
        while pos > 0:
            size = min(CHUNK_BYTES, pos)
            pos -= size
            handle.seek(pos)
            parts = (handle.read(size) + carry).split(b'\n')
            carry = parts[0]
            for part in reversed(parts[1:]):
                if part.strip():
                    yield part
        if carry.strip():
            yield carry


def last_turn_events(path: str) -> list[Event]:
    """取最後一個真使用者訊息之後的所有工具呼叫(依發生順序)。

    從檔尾往前掃,遇到真使用者訊息就停;整個檔都沒有真使用者訊息時回傳全部工具呼叫。
    不要求回合起點有 timestamp(loop_telemetry.split_turns 會丟掉這種回合,這裡刻意不同)。

    Args:
        path: transcript(jsonl)路徑。

    Returns:
        工具呼叫清單。
    """
    reversed_events: list[Event] = []
    for raw in _reverse_lines(path):
        found = classify_line(raw)
        if found is None:
            continue
        if found[0] == 'user':
            break
        reversed_events.extend(reversed(found[1]))  # type: ignore[arg-type]
    reversed_events.reverse()
    return reversed_events


def _when_regex(pattern: str) -> 're.Pattern[str]':
    """把 PowerShell -like 樣式(反斜線視同正斜線,`*` `?` `[...]`)轉成不分大小寫的正規式。"""
    pattern = pattern.replace('\\', '/')
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == '*':
            out.append('.*')
        elif ch == '?':
            out.append('.')
        elif ch == '[':
            end = pattern.find(']', i + 2)
            if end == -1:
                out.append(re.escape(ch))
            else:
                out.append('[' + pattern[i + 1:end].replace('\\', '\\\\') + ']')
                i = end
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile(''.join(out), re.IGNORECASE | re.DOTALL)


def when_match(patterns: list[str], rel_path: str) -> bool:
    """相對路徑是否符合任一 when 樣式(等同 quality-gate.ps1 的 Test-WhenMatch)。

    Args:
        patterns: when 樣式清單。
        rel_path: 相對契約根、正斜線的路徑。

    Returns:
        任一樣式整串符合為 True。
    """
    for pattern in patterns:
        try:
            if _when_regex(pattern).fullmatch(rel_path):
                return True
        except re.error:
            continue
    return False


def _load_entries(contract_file: str) -> list[Entry]:
    """讀契約檔,回傳有 when 的條目 (command, when 樣式);字串條目與無 when 的條目不收;壞檔回空。"""
    try:
        with open(contract_file, encoding='utf-8-sig') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    entries: list[Entry] = []
    if not isinstance(data, dict):
        return entries
    for value in data.values():
        if not isinstance(value, dict):
            continue
        when = value.get('when')
        command = value.get('command')
        patterns = [when] if isinstance(when, str) else (
            [str(p) for p in when] if isinstance(when, list) else [])
        if patterns:
            entries.append((command if isinstance(command, str) else '', patterns))
    return entries


def extract_identifiers(command: str) -> list[str]:
    """從契約條目的 command 抽出「測試識別字」(小寫、反斜線)。

    識別字有兩種:以 .ps1 或 .py 結尾的路徑的檔名;pytest 指令裡不以副檔名結尾、看起來是目錄的
    路徑參數的最後兩段(上一層\\最後一層)。其他指令的目錄參數是掃描範圍不是測試,不算。通用直譯器與選項因為沒有路徑分隔字元也不是 .ps1/.py 而不算;
    quality-gate.ps1 本身不當識別字,免得條目指令一跑就把「跑過關卡」判成已驗。

    Args:
        command: 契約條目的 command 字串。

    Returns:
        識別字清單(去重、保持順序)。
    """
    found: list[str] = []
    takes_dirs = 'pytest' in command.lower()
    for token in re.split(r'\s+', command):
        for part in token.split(','):
            part = part.strip('\'"').replace('/', '\\')
            if not part or part.startswith('-'):
                continue
            segments = [s for s in part.split('\\') if s]
            if not segments:
                continue
            last = segments[-1].lower()
            if last.endswith(('.ps1', '.py')):
                ident = last
            elif takes_dirs and '\\' in part and '.' not in last[1:]:
                ident = '\\'.join(s.lower() for s in segments[-2:])
            else:
                continue
            if ident != GATE_NAME and ident not in found:
                found.append(ident)
    return found


def _ident_in(ident: str, command: str) -> bool:
    """識別字是否出現在指令中(不分大小寫、正反斜線視為相同;前一字元不可是英數、底線、連字號)。"""
    haystack = command.lower().replace('/', '\\')
    return re.search(r'(?<![A-Za-z0-9_-])' + re.escape(ident), haystack) is not None


def _norm(path: str) -> str:
    """路徑正規化:小寫、正斜線、/c/ 換成 c:/、去掉 . 與 ..。"""
    path = re.sub(r'^/([a-z])(?=/|$)', r'\1:', path.strip('"\'').replace('\\', '/').lower())
    return posixpath.normpath(path)


def covers(command: str, full: str, root: str) -> bool:
    """指令是否跑了涵蓋該檔的完整檢查(quality-gate.ps1、hx test、hx full)。

    quality-gate.ps1 有寫 -Changed 且列的是明確路徑時,要列到該檔才算;用變數就無從得知,照算。

    Args:
        command: Bash/PowerShell 指令原文。
        full: 改過的檔(絕對路徑)。
        root: 該檔的契約根。

    Returns:
        有涵蓋為 True。
    """
    moves: list[str] = []  # 依序 cd 過的目錄
    moved_root = re.search(r'\bHX_ROOT\s*=', command)  # 環境變數會讓 hx 改查別的專案
    for part in PART_RE.findall(JOIN_RE.sub(' ', command).replace('>&', '>')):
        moved = CD_RE.match(part)
        if moved:
            moves.append(moved.group(1))
            continue
        if GATE_RE.search(part):
            changed = CHANGED_RE.search(part)
            if changed is None or _lists(REDIR_RE.split(changed.group(1))[0], full, root):
                return True
        if not moved_root and _hx_runs_all(part, root, moves):
            return True
    return False


def _lists(changed: str, full: str, root: str) -> bool:
    """-Changed 的內容有沒有列到該檔;含變數時無從得知,照算有。"""
    if '$' in changed:
        return True
    target = _norm(full)
    for word in WORD_RE.findall(changed):  # 引號裡的空白是路徑的一部分
        for item in re.split(r'[,;]', word.strip('"\'')):
            if item and target in (_norm(item), _norm(root + '/' + item)):
                return True
    return False


def _locate(script: str, moves: list[str]) -> str:
    """由先前的 cd 推出腳本的絕對路徑;推不出來(沒有絕對路徑可依據或含變數)回空字串。"""
    tail = [script]
    for step in ['', *moves][::-1]:
        if re.match(r'["\']?(?:[A-Za-z]:)?[\\/]', tail[-1]):
            return _norm('/'.join(p.strip('"\'') for p in reversed(tail)))
        if not step or re.search(r'[$~]', step):
            break
        tail.append(step)
    return ''


def _hx_runs_all(part: str, root: str, moves: list[str]) -> bool:
    """這段指令是否執行了 hx test(不限定項目)或 hx full,而且對象是 root。

    Args:
        part: 一段指令。
        root: 契約根。
        moves: 同一個指令裡先前依序 cd 過的目錄。
    """
    match = HX_RE.match(part)
    if match is None:
        return False
    words = [w.strip('"\'') for w in WORD_RE.findall(REDIR_RE.split(match.group(2))[0])]
    target = CLAUDE_ROOT
    if '--root' in words[:-1]:  # hx 只認分開寫的 --root
        at = words.index('--root')
        target = words[at + 1]
        del words[at:at + 2]
    else:  # 沒指定就是檢查 hx 自己所在的那個專案;推不出位置時當成 .claude 的
        script = _locate(match.group(1), moves)
        target = re.sub(r'/scripts/harness/hx\.\w+$', '', script) or CLAUDE_ROOT
    return words in (['test'], ['full']) and _norm(target) == _norm(root)


def find_contract(start_dir: str, cache: ContractCache) -> 'tuple[str, list[Entry]] | None':
    """從目錄往上找第一個 .claude\\quality.json,回傳 (契約根, 條目);找不到回 None。"""
    visited: list[str] = []
    cur = os.path.abspath(start_dir)
    result: 'tuple[str, list[Entry]] | None' = None
    while True:
        if cur in cache:
            result = cache[cur]
            break
        visited.append(cur)
        candidate = os.path.join(cur, '.claude', 'quality.json')
        if os.path.isfile(candidate):
            result = (cur, _load_entries(candidate))
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    for directory in visited:
        cache[directory] = result
    return result


def evaluate(events: list[Event], cache: 'ContractCache | None' = None) -> Verdict:
    """對一個回合的工具呼叫做完成閘判定(hook 與重播工具共用)。

    Args:
        events: 該回合依序的 (工具名, tool_input)。
        cache: 契約檔查詢快取(重播時跨回合共用);None 表示每次新建。

    Returns:
        判定結果。
    """
    if cache is None:
        cache = {}
    verdict = Verdict()
    last_edit: dict[str, int] = {}
    file_entries: dict[str, list[Entry]] = {}
    last_idx = -1
    for idx, (name, tool_input) in enumerate(events):
        key = EDIT_TOOLS.get(name)
        if key is None:
            continue
        raw_path = tool_input.get(key)
        if not isinstance(raw_path, str) or not os.path.isabs(raw_path):
            continue
        full = os.path.normpath(raw_path)
        contract = find_contract(os.path.dirname(full), cache)
        if contract is None:
            continue
        root, entries = contract
        rel = os.path.relpath(full, root).replace('\\', '/')
        if rel == '..' or rel.startswith('../'):
            continue
        matching = [e for e in entries if when_match(e[1], rel)]
        if not matching:
            continue
        last_idx = idx
        if full.lower() not in last_edit:
            verdict.files.append(full)
            verdict.roots.append(root)
            file_entries[full.lower()] = matching
        last_edit[full.lower()] = idx
    if last_idx < 0:
        return verdict
    verdict.later_shell = _shell_commands(events[last_idx + 1:])
    for full, root in zip(verdict.files, verdict.roots):
        later = events[last_edit[full.lower()] + 1:]
        # 規則 A:該檔最後一次改動之後派了 verifier(它的指令在子代理 transcript,這裡看不到)
        if any(name in AGENT_TOOLS and str(tool_input.get('subagent_type')).lower()
               == VERIFIER_TYPE for name, tool_input in later):
            continue
        after = _shell_commands(later)
        if any(covers(c, full, root) for c in after):
            continue
        # 規則 B:有指令含符合條目的任一測試識別字
        idents = [i for cmd, _ in file_entries[full.lower()] for i in extract_identifiers(cmd)]
        if any(_ident_in(i, c) for i in idents for c in after):
            continue
        verdict.pending_files.append(full)
        verdict.pending_roots.append(root)
    verdict.violation = bool(verdict.pending_files)
    return verdict


def _shell_commands(events: list[Event]) -> list[str]:
    """取出事件中 Bash/PowerShell 的 command 字串(依序)。"""
    return [tool_input['command'] for name, tool_input in events
            if name in SHELL_TOOLS and isinstance(tool_input.get('command'), str)]


def read_mode(config_path: str) -> str:
    """讀 done_gate.json 的 mode;讀不到或值不認得一律當 log。"""
    try:
        with open(config_path, encoding='utf-8-sig') as handle:
            mode = json.load(handle).get('mode')
    except (OSError, ValueError, AttributeError):
        return 'log'
    return mode if mode in ('log', 'block') else 'log'


def _counter_path(session_id: str) -> str:
    """熔斷計數檔路徑:%TEMP%\\claude-done-gate\\<session_id>.json。"""
    safe = re.sub(r'[^A-Za-z0-9_.-]', '_', session_id) or 'unknown'
    return os.path.join(tempfile.gettempdir(), 'claude-done-gate', safe + '.json')


def _read_blocks(path: str) -> int:
    """讀已擋次數;檔案不存在或壞掉回 0。"""
    try:
        with open(path, encoding='utf-8') as handle:
            blocks = json.load(handle).get('blocks')
    except (OSError, ValueError, AttributeError):
        return 0
    return blocks if isinstance(blocks, int) and not isinstance(blocks, bool) else 0


def _write_blocks(path: str, blocks: int) -> None:
    """寫入已擋次數;寫失敗就算了(最壞情況是多擋幾次,不影響放行的底線)。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump({'blocks': blocks}, handle)
    except OSError:  # noqa: BLE001 -- 狀態或 log 檔寫入失敗不影響放行(hook 必須 fail-open)
        pass


def build_reason(verdict: Verdict) -> str:
    """組 block 的 reason 文字:列出被改的檔,並給出要跑的 quality-gate 指令。"""
    root = verdict.pending_roots[-1]
    same_root = [f for f, r in zip(verdict.pending_files, verdict.pending_roots) if r == root]
    shown = ', '.join(same_root[:MAX_LISTED])
    if len(same_root) > MAX_LISTED:
        shown += ' 等 %d 個' % (len(same_root) - MAX_LISTED)
    gate = os.path.join(CLAUDE_ROOT, 'scripts', 'quality-gate.ps1')
    return ('本回合改了有專屬測試的檔(' + shown + '),收尾前先跑:pwsh -NoProfile -File '
            + gate + ' -Root ' + root + ' -Changed ' + ','.join(same_root)
            + ' 。跑完再收尾;失敗就修,或在回覆寫明沒修的原因。')


def _append_log(session_id: str, verdict: Verdict) -> None:
    """log 模式:在 <R>\\logs\\done-gate.log 追加一行 WOULD-BLOCK;寫失敗就略過。"""
    stamp = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    line = '\t'.join([stamp, session_id, 'WOULD-BLOCK', '; '.join(verdict.pending_files)]) + '\n'
    try:
        log_path = os.path.join(CLAUDE_ROOT, 'logs', 'done-gate.log')
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, 'ab') as handle:
            handle.write(line.encode('utf-8'))
    except OSError:  # noqa: BLE001 -- 狀態或 log 檔寫入失敗不影響放行(hook 必須 fail-open)
        pass


def _run() -> int:
    """讀 stdin 的 Stop 事件並判定;回傳結束碼(恆為 0)。"""
    raw = sys.stdin.buffer.read().decode('utf-8', errors='replace')
    if raw[:1] == '﻿':
        raw = raw[1:]
    if not raw.strip():
        return 0
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        return 0
    cwd = payload.get('cwd')
    if isinstance(cwd, str) and ISOLATED_CWD_RE.search(cwd):
        return 0
    transcript = payload.get('transcript_path')
    if not isinstance(transcript, str) or not os.path.isfile(transcript):
        return 0
    verdict = evaluate(last_turn_events(transcript))
    if not verdict.violation:
        return 0
    session_id = payload.get('session_id')
    session_id = session_id if isinstance(session_id, str) else ''
    if read_mode(os.path.join(HOOKS_DIR, 'done_gate.json')) != 'block':
        _append_log(session_id, verdict)
        return 0
    counter = _counter_path(session_id)
    blocks = _read_blocks(counter)
    if blocks >= MAX_BLOCKS:
        return 0
    _write_blocks(counter, blocks + 1)
    out = json.dumps({'decision': 'block', 'reason': build_reason(verdict)},
                     ensure_ascii=False, separators=(',', ':'))
    sys.stdout.buffer.write(out.encode('utf-8'))
    sys.stdout.buffer.flush()
    return 0


def main() -> int:
    """hook 進入點;任何例外一律放行(exit 0、不輸出),與其他 hook 的 fail-open 做法一致。"""
    try:
        return _run()
    except Exception:  # noqa: BLE001 -- 設計規定 fail-open:出錯就放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
