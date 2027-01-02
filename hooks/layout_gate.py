"""layout_gate.py -- 版面閘(Stop hook)。

設計:docs\\designs\\2026-12-24-版面與指示檢查.md。
這一輪交付了給人看的檔(網頁、簡報、Word、PDF、樣式檔),卻沒用 scripts\\layout\\layout_check.py
檢查過「目前這一版」,或檢查結果還有必改的項目,就擋下 Stop,把要跑的指令交回主對話。

怎麼認定看過:檢查報告以檔案內容的雜湊命名,檔案一改就對不上,要重新檢查。
放行的底線:同一則使用者訊息最多擋 MAX_BLOCKS 次;檢查程式自己沒跑成(報告有 error)就放行;
任何例外都放行並記 log;無頭 session、隔離資料夾、有子代理在跑時不檢查。

設定:同目錄 layout_gate.json,mode 是 block(擋)、log(只記錄)、off(不檢查);讀不到當 log。
紀錄:<.claude>\\logs\\layout-gate.log。只用標準庫,不呼叫模型。
"""
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from urllib.parse import unquote

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOOKS_DIR)
from done_gate import ISOLATED_CWD_RE, _reverse_lines, classify_line  # noqa: E402
from stop_judge import WAITING_TYPES  # noqa: E402

MAX_BLOCKS = 2
PAGES = ('.html', '.htm', '.svg')
STYLES = ('.css', '.scss', '.vue', '.svelte')
COMPONENTS = ('.tsx', '.jsx')
DOCUMENTS = ('.pptx', '.docx', '.pdf')
# tsx、jsx 只有動到畫面標記或樣式才算,純邏輯修改不算
# (TypeScript 的泛型 useState<string>() 與比較式 a < b 不是標記)
MARKUP_RE = re.compile(
    r'className|style=|</[A-Za-z]|(?<![\w)\]])<[A-Za-z][\w.]*(?:\s+[\w-]+=|\s*/?>(?!\())')
SKIP_PATH_RE = re.compile(
    r'[\\/](?:tests?|__tests__|node_modules|dist|build|file-history|fixtures|state)[\\/]',
    re.IGNORECASE)
MENTION_RE = re.compile(r'\.(?:html?|svg|pptx|docx|pdf)(?![A-Za-z0-9])', re.IGNORECASE)
MAX_MENTIONS = 30
MAX_PATH = 160
URL_RE = re.compile(r'\b(?:https?|ftp)://[^\s<>"\'`)\]，。、；）」]+', re.IGNORECASE)
# 檔案真的是下載或還原來的才算;用 curl 看自己的網頁、上傳檔案、git show 看紀錄都不算。
# ARGS 是同一個指令的參數(引號裡的 & 和 ; 不算結束,可用 \ 或 ` 接下一行),NAME 換成檔名
ARGS = r"""(?:[\\`]\r?\n|"[^"\n]*"|'[^'\n]*'|[^;&|\n"'])*?"""
TOKEN = r"""("[^"\n]*NAME"|'[^'\n]*NAME'|[^\s"']*NAME)"""
LINK = r"""("[^"\n]*NAME(?:\?[^"\n]*)?"|'[^'\n]*NAME(?:\?[^'\n]*)?'|[^\s"']*NAME)"""
DOWNLOADS = tuple(
    text.replace('ARGS', ARGS).replace('TOKEN', TOKEN).replace('LINK', LINK) for text in (
        r'\b(?i:curl|firecrawl|wget|iwr|Invoke-WebRequest)\bARGS\s'
        r'(?:-\w*[oO]|--output(?:-document)?|(?i:-OutFile))[ =]*TOKEN',
        r'\bcurl\bARGS\s(?:-\w*O|--remote-name)\bARGS\sLINK',
        r'\bwget\b(?!ARGS\s-\w*O)ARGS\sLINK',
        r'\bgh\s+(?:release|run)\s+download\bARGS\sTOKEN',
        r'\bgit\s+(?:checkout|restore)\b(?!ARGS\s--staged\b)ARGS\sTOKEN',
        r'\b(?:curl|gh\s+api|git\s+show)\bARGS>\s*TOKEN'))
MAX_LISTED = 5


@dataclass
class Finding:
    """一個還不能交付的檔:路徑、必改項目(空的代表還沒檢查過)。"""

    path: str
    must: list[str] = field(default_factory=list)


def read_turn(path: str) -> tuple[str, list[tuple[str, dict]]]:
    """取這一輪起點的時間戳與工具呼叫(依發生順序)。

    Args:
        path: transcript(jsonl)路徑。

    Returns:
        (時間戳,沒有時是空字串;工具呼叫清單)。
    """
    events: list[tuple[str, dict]] = []
    stamp = ''
    for raw in _reverse_lines(path):
        found = classify_line(raw)
        if found is None:
            continue
        if found[0] == 'user':
            stamp = str(found[1] or '')
            break
        events.extend(reversed(found[1]))  # type: ignore[arg-type]
    events.reverse()
    return stamp, events


def _started(stamp: str) -> 'float | None':
    """時間戳轉成 epoch 秒;看不懂回 None。"""
    try:
        return datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def _resolve(path: str, cwd: str) -> str:
    """整理路徑:解開 %20、補上 cwd、/c/ 換成 c:/。"""
    path = re.sub(r'^/([A-Za-z])/', r'\1:/', unquote(path.strip().strip('"\'')))
    return os.path.normpath(os.path.join(cwd, path))


def _is_scratch(path: str) -> bool:
    """暫存資料夾或測試、建置產物裡的檔不是成品。"""
    temp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    inside = os.path.normcase(os.path.realpath(path)).startswith(temp + os.sep)
    return inside or SKIP_PATH_RE.search(path) is not None


def _edited(name: str, data: dict) -> str:
    """Edit/Write 改到看得見的檔時回傳路徑,否則空字串。"""
    path = data.get('file_path')
    if name not in ('Edit', 'Write') or not isinstance(path, str):
        return ''
    kind = os.path.splitext(path)[1].lower()
    if kind in COMPONENTS:
        text = str(data.get('new_string') or data.get('content') or '')
        return path if MARKUP_RE.search(text) else ''
    return path if kind in PAGES + STYLES else ''


def _sent(name: str, data: dict) -> list[str]:
    """發布或傳給使用者的檔。"""
    files = data.get('files')
    if name == 'Artifact' and isinstance(data.get('file_path'), str):
        return [data['file_path']]
    if not isinstance(files, list):
        return []
    if name.endswith('publish_files'):
        return [f['path'] for f in files if isinstance(f, dict) and isinstance(f.get('path'), str)]
    return [f for f in files if isinstance(f, str)] if name == 'SendUserFile' else []


def mentioned(reply: str, cwd: str) -> list[str]:
    """回覆裡提到而且真的存在的檔。

    檔名可能有空格、括號或緊接在中文後面,看文字分不出從哪裡開始,
    所以從副檔名往左,由長到短找第一個真的存在的路徑。

    Args:
        reply: AI 的最後回覆。
        cwd: 相對路徑的起點。
    """
    found: list[str] = []
    reply = URL_RE.sub(' ', reply)
    for match in list(MENTION_RE.finditer(reply))[:MAX_MENTIONS]:
        left = reply[reply.rfind('\n', 0, match.start()) + 1:match.end()][-MAX_PATH:]
        for start in range(len(left) - len(match.group())):
            path = _resolve(left[start:], cwd)
            if path.startswith('\\\\') and not cwd.startswith('\\\\'):
                continue  # 網路磁碟的寫法,連不上時一次要等二十幾秒
            if os.path.isfile(path):
                found.append(path)
                break
    return found


def _downloaded(path: str, commands: list[str]) -> bool:
    """這一輪的指令是否把這個檔下載或還原下來。"""
    name = r'(?<![\w.-])(?i:%s)(?![\w.-])' % re.escape(os.path.basename(path))
    for rule in DOWNLOADS:
        for command in commands:
            for match in re.finditer(rule.replace('NAME', name), command):
                target = match.group(1).strip('"\'')
                target = re.sub(r'^/tmp/', lambda _: tempfile.gettempdir() + '/', target)
                whole = re.match(r'/|[A-Za-z]:[\\/]', target)  # 寫了完整路徑就要是同一個檔
                if not whole or os.path.normcase(_resolve(target, '')) == os.path.normcase(path):
                    return True
    return False


def deliverables(events: list[tuple[str, dict]], reply: str, cwd: str,
                 started: 'float | None') -> list[str]:
    """列出這一輪交付、要檢查版面的檔(存在的絕對路徑,去重)。

    Args:
        events: 這一輪的工具呼叫。
        reply: AI 的最後回覆。
        cwd: 主對話的工作目錄。
        started: 這一輪開始的時間;None 時不看回覆裡提到的檔。
    """
    found: list[str] = []
    commands: list[str] = []
    for name, data in events:
        edited = _edited(name, data)
        if edited and not _is_scratch(_resolve(edited, cwd)):
            found.append(_resolve(edited, cwd))
        found += [_resolve(p, cwd) for p in _sent(name, data)
                  if os.path.splitext(p)[1].lower() in PAGES + STYLES + DOCUMENTS]
        if name in ('Bash', 'PowerShell'):
            commands.append(str(data.get('command') or ''))
    if started is not None:
        found += [p for p in mentioned(reply, cwd)
                  if os.path.getmtime(p) >= started and not _downloaded(p, commands)]
    unique = {os.path.normcase(p): p for p in reversed(found) if os.path.isfile(p)}
    # 簡報或 Word 和它轉出來的 PDF 內容相同,同時交付時只檢查 PDF
    return [p for key, p in reversed(unique.items())
            if not (key.endswith(('.pptx', '.docx')) and key[:-5] + '.pdf' in unique)]


def state_dir() -> str:
    """檢查報告的資料夾(與 layout_check.py 的 STATE 相同)。"""
    return os.environ.get('LAYOUT_STATE') or os.path.join(
        os.path.expanduser('~'), '.claude', 'state', 'layout')


def judge(path: str) -> 'Finding | None':
    """這個檔目前這一版能不能交付;可以就回 None。"""
    with open(path, 'rb') as handle:
        name = hashlib.sha256(handle.read()).hexdigest()[:32]
    try:
        with open(os.path.join(state_dir(), name + '.json'), encoding='utf-8') as handle:
            report = json.load(handle)
    except (OSError, ValueError):
        return Finding(path)
    if not isinstance(report, dict):
        return Finding(path)
    must = [str(m) for m in report.get('must') or []]
    if must:
        return Finding(path, must)
    if report.get('error'):
        return None
    return Finding(path) if report.get('look') == 'skipped' else None


def build_reason(findings: list[Finding], blocks: int) -> str:
    """組擋下時交回主對話的說明。"""
    lines = ['[layout-gate] 這一輪有給人看的檔案還不能交付(第 %d 次,最多 %d 次)。' % (blocks, MAX_BLOCKS)]
    waiting = [f.path for f in findings if not f.must]
    for item in [f for f in findings if f.must][:MAX_LISTED]:
        lines.append('還有必改的項目:' + item.path)
        lines += ['  - ' + m for m in item.must[:MAX_LISTED]]
    script = os.path.join(os.path.dirname(HOOKS_DIR), 'scripts', 'layout', 'layout_check.py')
    if waiting:
        lines.append('還沒檢查目前這一版:' + '、'.join(waiting[:MAX_LISTED]))
    direct = [f.path for f in findings
              if os.path.splitext(f.path)[1].lower() in PAGES + DOCUMENTS]
    sources = [f.path for f in findings if f.path not in direct]
    python = '"%s" -X utf8 "%s"' % (sys.executable, script)
    lines.append('要做的事:%s執行下面的指令(逾時設 300 秒),打開截圖自己看一遍,把必改的修掉。改過檔案要再跑一次。' % (
        '先修必改的項目,再' if len(waiting) < len(findings) else ''))
    if direct:
        lines.append('%s %s' % (python, ' '.join('"%s"' % p for p in direct[:MAX_LISTED])))
    if sources:
        lines.append('%s <實際開得到的網址或 html 檔> --covers %s' % (
            python, ' '.join('"%s"' % p for p in sources[:MAX_LISTED])))
    lines.append('檢查判斷錯了、這次改動看不見、或使用者明說要這樣,就在回覆用一句話講清楚後收尾。'
                 '最後的回覆要完整,使用者可能只看最後一則。')
    return '\n'.join(lines)


def _state_path(session_id: str) -> str:
    """計數檔:%TEMP%\\claude-layout-gate\\<session_id>.json。"""
    safe = re.sub(r'[^A-Za-z0-9_.-]', '_', session_id) or 'unknown'
    return os.path.join(tempfile.gettempdir(), 'claude-layout-gate', safe + '.json')


def read_blocks(path: str, key: str, active: bool) -> int:
    """這則使用者訊息已擋過幾次;active 為 True(擋下後的延續)時就算識別對不上也沿用。"""
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
        blocks = int(data['blocks'])
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    return blocks if active or data.get('key') == key else 0


def _write_blocks(path: str, key: str, blocks: int) -> bool:
    """寫入計數;寫不進去回 False(呼叫端就不擋,否則無從限制次數)。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as handle:
            json.dump({'key': key, 'blocks': blocks}, handle)
    except OSError:
        return False
    return True


def _mode() -> str:
    """讀設定;讀不到或不認得時當 log。"""
    try:
        with open(os.path.join(HOOKS_DIR, 'layout_gate.json'), encoding='utf-8-sig') as handle:
            mode = json.load(handle)['mode']
    except (OSError, ValueError, KeyError, TypeError):
        return 'log'
    return mode if mode in ('block', 'log', 'off') else 'log'


def _log(session_id: str, *fields: object) -> None:
    """在 <.claude>\\logs\\layout-gate.log 追加一行;寫失敗就略過。"""
    stamp = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    line = '\t'.join([stamp, session_id] + [re.sub(r'\s+', ' ', str(f)) for f in fields]) + '\n'
    try:
        path = os.path.join(os.path.dirname(HOOKS_DIR), 'logs', 'layout-gate.log')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'ab') as handle:
            handle.write(line.encode('utf-8'))
    except OSError:  # noqa: BLE001 -- log 寫不進去不影響放行
        pass


def _run() -> int:
    """讀 stdin 的 Stop 事件並判定;回傳結束碼(恆為 0)。"""
    if os.environ.get('STOP_JUDGE_CHILD') or os.environ.get('CLAUDE_CODE_ENTRYPOINT') == 'sdk-cli':
        return 0
    payload = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', errors='replace') or 'null')
    mode = _mode()
    if not isinstance(payload, dict) or mode == 'off':
        return 0
    cwd = str(payload.get('cwd') or '')
    transcript = payload.get('transcript_path')
    if ISOLATED_CWD_RE.search(cwd) or not isinstance(transcript, str) \
            or not os.path.isfile(transcript):
        return 0
    if any(isinstance(t, dict) and t.get('type') in WAITING_TYPES
           for t in payload.get('background_tasks') or []):
        return 0
    stamp, events = read_turn(transcript)
    reply = str(payload.get('last_assistant_message') or '')
    files = deliverables(events, reply, cwd, _started(stamp))
    findings = [f for f in map(judge, files) if f is not None]
    if not files:
        return 0
    session_id = str(payload.get('session_id') or '')
    if not findings:
        _log(session_id, 'PASS', *files)
        return 0
    state = _state_path(session_id)
    blocks = read_blocks(state, stamp, payload.get('stop_hook_active') is True)
    summary = ['%s(%s)' % (f.path, '必改 %d' % len(f.must) if f.must else '沒檢查') for f in findings]
    if blocks >= MAX_BLOCKS:
        _log(session_id, 'SKIP', 'max-blocks', *summary)
        return 0
    if mode != 'block' or not _write_blocks(state, stamp, blocks + 1):
        _log(session_id, 'WOULD-BLOCK', *summary)
        return 0
    _log(session_id, 'BLOCK', *summary)
    out = json.dumps({'decision': 'block', 'reason': build_reason(findings, blocks + 1)},
                     ensure_ascii=False)
    sys.stdout.buffer.write(out.encode('utf-8'))
    sys.stdout.buffer.flush()
    return 0


def main() -> int:
    """hook 進入點;任何例外一律放行。"""
    try:
        return _run()
    except Exception as exc:  # noqa: BLE001 -- 出錯就放行,不能讓檢查卡住主對話
        _log('', 'ERROR', type(exc).__name__, exc)
        return 0


if __name__ == '__main__':
    sys.exit(main())
