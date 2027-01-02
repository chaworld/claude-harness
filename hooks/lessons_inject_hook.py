"""lessons_inject_hook.py -- SubagentStart hook。

設計:docs\\designs\\2026-12-02-hook-python-改寫.md。只對會動手的助手(general-purpose、
implementer、code-test、codex、agy),依派工單內容的固定詞表(加上 cwd 的中文/WSL 特徵),
比對 harness\\41-lessons.md 的條目標題;詞分數 = 1 / 命中該詞的標題數,條目分數 = 總和,
達門檻(預設 1.1)才列,最多 3 條。派工單取自 transcript_path 檔尾(<= 512KB)由後往前
最近一筆 subagent_type 等於 agent_type 的 Agent/Task tool_use(general-purpose 可省略)。
命令列參數沿用 .ps1 的拼法:-LessonsPath、-HitsLog、-MinScore(參數名不分大小寫)。
任何例外 fail-open(exit 0、不輸出)。只用標準庫。
"""
import json
import os
import re
import sys

_ALLOWED_TYPES = ('general-purpose', 'implementer', 'code-test', 'codex', 'agy')
_VOCAB_TERMS = (
    'gradle', 'adb', 'android', 'apk', 'kotlin', 'pytest', 'ruff', 'npm', 'node', 'docker', 'wsl',
    'heredoc', 'CRLF', 'cp950', 'Word', 'docx', 'pptx', 'PDF', 'xlsx',
    'firecrawl', 'playwright', 'chrome', 'qmd', 'Canva', 'Gemini', 'sounddevice',
    'worktree', '突變')
_MAX_LESSONS = 3
_MAX_CHARS = 1500
_TAIL_BYTES = 512 * 1024
_DEFAULT_THRESHOLD = 1.1
_BOM = chr(0xFEFF)
_LS = chr(0x2028)
_PS = chr(0x2029)

# .NET 的 \s 與 String.Trim() 認定的空白字元(Python 的 \s 還多了 \x1c-\x1f,所以不直接用)。
_WS_CP = (0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0x85, 0xA0, 0x1680, 0x2028, 0x2029, 0x202F,
          0x205F, 0x3000) + tuple(range(0x2000, 0x200B))
_WS_CHARS = ''.join(chr(c) for c in _WS_CP)
_WS = ''.join('\\x%02x' % c if c < 0x100 else '\\' + 'u%04x' % c for c in _WS_CP)
_S = '[' + _WS + ']'

# ---- 正規表示式(逐條對應 .ps1) ----
_RE_ISOLATED_CWD = 'eval-cwd|bench-runs|-scratchpad-'
_RE_NON_ASCII = r'[^\x00-\x7F]'
_RE_WSL = '(?i)wsl'
_RE_ASCII_TERM = r'^[\x00-\x7F]+$'
_RE_TITLE = ('^##' + _S + r'+L(\d+)' + _S + r'*\|' + _S + r'*[^|]*\|' + _S + '*(.+?)' + _S + '*$')
_RE_NUMBER = '[+-]?(?:[0-9]+[.]?[0-9]*|[.][0-9]+)(?:[eE][+-]?[0-9]+)?'
_SPECIAL_NUMBERS = ('nan', 'infinity', '+infinity', '-infinity')

_HEAD = '【相關踩坑紀錄(自動比對標題,僅供參考)】\n'


def _utf8(text: str) -> bytes:
    """把字串編成 UTF-8;孤立的 surrogate 與 .NET 一樣換成 U+FFFD。

    Args:
        text: 要輸出的文字。

    Returns:
        UTF-8 位元組。
    """
    try:
        return text.encode('utf-8')
    except UnicodeEncodeError:
        return text.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace').encode('utf-8')


def _u16len(text: str) -> int:
    """字串的 UTF-16 單位數(等同 .NET String.Length)。"""
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2


def _parse_args(argv: list[str]) -> dict[str, str]:
    """解析 PowerShell 風格的命令列(-LessonsPath X、-HitsLog Y;參數名不分大小寫)。

    Args:
        argv: 不含腳本名的參數。

    Returns:
        小寫參數名對應的值;沒給的參數不會出現在結果裡。
    """
    parsed: dict[str, str] = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith('-') and len(arg) > 1:
            name, sep, inline = arg[1:].partition(':')
            if sep:
                parsed[name.lower()] = inline
            elif i + 1 < len(argv):
                parsed[name.lower()] = argv[i + 1]
                i += 1
        i += 1
    return parsed


def _claude_home_file(*parts: str) -> str:
    """組出 %USERPROFILE%\\.claude 底下的預設檔案路徑。"""
    home = os.environ.get('USERPROFILE') or os.path.expanduser('~')
    return os.path.join(home, '.claude', *parts)


def _pstr(value: object) -> str:
    """等同 PowerShell 的 [string] 轉型(缺值為空字串)。"""
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'True' if value else 'False'
    if isinstance(value, (str, int, float)):
        return str(value)
    return ''


def _jstr(obj: object, key: str) -> str:
    """取 JSON 物件的字串欄位;不是物件或欄位不是字串就回空字串。"""
    if isinstance(obj, dict):
        value = obj.get(key)
        if isinstance(value, str):
            return value
    return ''


def _json_compact(obj: object) -> str:
    """壓縮 JSON;U+2028/2029 比照 PowerShell 的 ConvertTo-Json 轉成 \\u 跳脫。"""
    text = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
    return text.replace(_LS, '\\u2028').replace(_PS, '\\u2029')


def _parse_threshold(text: str) -> float:
    """解析門檻字串(等同 double.TryParse 的 Float 樣式、不分文化);失敗回預設 1.1。"""
    stripped = text.strip(_WS_CHARS)
    if re.fullmatch(_RE_NUMBER, stripped) or stripped.lower() in _SPECIAL_NUMBERS:
        return float(stripped)
    return _DEFAULT_THRESHOLD


def _term_matcher(term: str):
    """回傳判斷「文字是否提到該詞」的函式(不分大小寫)。

    ASCII 詞要求左邊不是英數、右邊不是底線(.ruff_cache 這類資料夾名不算提到);
    含非 ASCII 的詞直接子字串比對。

    Args:
        term: 詞。

    Returns:
        接收文字、回傳 bool 的函式。
    """
    if not term:
        return lambda text: False
    if re.search(_RE_ASCII_TERM, term, re.IGNORECASE):
        pattern = re.compile('(?<![A-Za-z0-9])' + re.escape(term) + '(?!_)', re.IGNORECASE)
        return lambda text: bool(text) and pattern.search(text) is not None
    lowered = term.lower()
    return lambda text: bool(text) and lowered in text.lower()


def _read_tail_text(path: str, max_bytes: int) -> str:
    """讀檔案最後 max_bytes 位元組;切點落在行中間時丟掉第一個不完整行。"""
    with open(path, 'rb') as handle:
        handle.seek(0, 2)
        length = handle.tell()
        start = max(0, length - max_bytes)
        handle.seek(start)
        data = handle.read(length - start)
    text = data.decode('utf-8', errors='replace')
    if start > 0:
        newline = text.find('\n')
        text = text[newline + 1:] if newline >= 0 else ''
    return text


def _dispatch_prompt(transcript_path: str, agent_type: str) -> str:
    """從 transcript 檔尾由後往前找最近一筆符合 agent_type 的 Agent/Task 派工單 prompt。"""
    if not transcript_path or not os.path.isfile(transcript_path):
        return ''
    text = _read_tail_text(transcript_path, _TAIL_BYTES)
    if not text:
        return ''
    for line in reversed(text.split('\n')):
        if 'tool_use' not in line or 'prompt' not in line:
            continue
        try:
            root = json.loads(line.strip(_WS_CHARS))
        except ValueError:
            continue
        message = root.get('message') if isinstance(root, dict) else None
        content = message.get('content') if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for item in reversed(content):
            if _jstr(item, 'type').lower() != 'tool_use':
                continue
            if _jstr(item, 'name').lower() not in ('agent', 'task'):
                continue
            tool_input = item.get('input')
            if tool_input is None:
                continue
            sub = _jstr(tool_input, 'subagent_type')
            matched = sub.lower() == agent_type.lower() or (agent_type == 'general-purpose'
                                                            and not sub)
            if not matched:
                continue
            prompt = _jstr(tool_input, 'prompt')
            if prompt:
                return prompt
    return ''


def _write_hit_log(hits_log: str, session_id: str, detail: str) -> None:
    """附加一行命中紀錄;HitsLog 為空字串或寫入失敗都靜默略過。"""
    try:
        if not hits_log:
            return
        directory = os.path.dirname(hits_log)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        stamp = now.strftime('%Y-%m-%dT%H:%M:%S') + '.%06d0Z' % now.microsecond
        record = {'ts': stamp, 'hook': 'lessons-inject', 'session_id': session_id,
                  'detail': detail}
        with open(hits_log, 'ab') as handle:  # 單次 append 寫入,多 session 並行安全
            handle.write(_utf8(_json_compact(record) + '\n'))
    except Exception:  # noqa: BLE001 -- 對應 .ps1 的 catch { }:紀錄失敗不影響 hook
        pass


def _load_titles(lessons_path: str) -> list[dict]:
    """讀 41-lessons.md,取出「## L<編號> | 日期 | 標題」的條目。"""
    with open(lessons_path, 'rb') as handle:
        data = handle.read()
    text = data.decode('utf-8-sig', errors='replace')
    titles: list[dict] = []
    for line in re.split(r'\r\n|\r|\n', text):
        if not line.startswith('##'):
            continue
        match = re.match(_RE_TITLE, line)
        if match:
            titles.append({'num': int(match.group(1)), 'title': match.group(2), 'hits': []})
    return titles


def _collect_keywords(cwd: str, prompt: str) -> list[str]:
    """由 cwd 特徵與派工單內容挑出關鍵字(小寫、去重、保持出現順序)。"""
    keywords: list[str] = []

    def add(word: str) -> None:
        """把關鍵字轉小寫後去重加入清單。"""
        lowered = word.lower()
        if word and lowered not in keywords:
            keywords.append(lowered)

    if re.search(_RE_NON_ASCII, cwd):
        add('中文')
    if re.search(_RE_WSL, cwd):
        add('WSL')
    if prompt:
        for term in _VOCAB_TERMS:
            if _term_matcher(term)(prompt):
                add(term)
    return keywords


def _score_titles(titles: list[dict], keywords: list[str], threshold: float) -> list[dict]:
    """稀有度加權:詞分數 = 1 / 命中標題數;條目分數 = 命中詞分數總和;低於門檻不列。"""
    for keyword in keywords:
        matches = _term_matcher(keyword)
        hit_titles = [t for t in titles if matches(t['title'])]
        if not hit_titles:
            continue
        for title in hit_titles:
            title['hits'].append(1.0 / len(hit_titles))
    scored: list[dict] = []
    for title in titles:
        score = 0.0
        for hit in title['hits']:
            score += hit
        if score >= threshold:
            scored.append({'num': title['num'], 'title': title['title'], 'score': score})
    scored.sort(key=lambda item: (-item['score'], -item['num']))
    return scored[:_MAX_LESSONS]


def _build_context(top: list[dict], lessons_path: str) -> tuple[str, list[dict]]:
    """組出注入字串(<= 1500 字元,超過就少列幾條);回傳字串與實際列出的條目。"""
    foot = '全文:' + lessons_path + ',搜尋編號。'
    used: list[dict] = []
    body = ''
    for item in top:
        candidate = body + '- L%d %s' % (item['num'], item['title']) + '\n'
        if _u16len(_HEAD + candidate + foot) > _MAX_CHARS:
            break
        body = candidate
        used.append(item)
    return _HEAD + body + foot, used


def _run(payload: dict, lessons_path: str, hits_log: str, min_score: str) -> int:
    """比對並輸出 additionalContext;沒有可注入的內容就回 0 且不輸出。"""
    agent_type = _pstr(payload.get('agent_type'))
    cwd = _pstr(payload.get('cwd'))
    session_id = _pstr(payload.get('session_id'))
    if re.search(_RE_ISOLATED_CWD, cwd, re.IGNORECASE):
        return 0
    if not os.path.isfile(lessons_path):
        return 0
    if agent_type not in _ALLOWED_TYPES:
        return 0
    try:
        prompt = _dispatch_prompt(_pstr(payload.get('transcript_path')), agent_type)
    except (OSError, ValueError):
        prompt = ''
    keywords = _collect_keywords(cwd, prompt)
    if not keywords:
        return 0
    top = _score_titles(_load_titles(lessons_path), keywords, _parse_threshold(min_score))
    if not top:
        return 0
    context, used = _build_context(top, lessons_path)
    if not used:
        return 0
    out = {'hookSpecificOutput': {'hookEventName': 'SubagentStart', 'additionalContext': context}}
    sys.stdout.buffer.write(_utf8(_json_compact(out)))
    sys.stdout.buffer.flush()
    detail = ('agent_type=' + agent_type + '; keywords=' + ','.join(keywords) + '; lessons='
              + ','.join('L%d' % item['num'] for item in used))
    _write_hit_log(hits_log, session_id, detail)
    return 0


def main() -> int:
    """hook 進入點:讀 stdin 的事件 JSON;任何例外一律放行(exit 0)。"""
    try:
        args = _parse_args(sys.argv[1:])
        lessons_path = args.get('lessonspath', _claude_home_file('harness', '41-lessons.md'))
        hits_log = args['hitslog'] if 'hitslog' in args else _claude_home_file(
            'docs', 'metrics', 'hook-hits.jsonl')
        min_score = args.get('minscore', '1.1')
        raw = sys.stdin.buffer.read().decode('utf-8', errors='replace')
        if raw[:1] == _BOM:
            raw = raw[1:]
        if not raw:
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return 0
        return _run(payload, lessons_path, hits_log, min_score)
    except Exception:  # noqa: BLE001 -- 設計規定 fail-open:出錯就放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
