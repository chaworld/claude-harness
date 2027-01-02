"""pitfall_guard.py -- 把 lessons-exp 實驗抓到的重踩條目做成指令判定的檢查。

來源:C:\\Users\\USER\\Desktop\\lessons-exp\\results.md(2026-12-10,8 次重踩)。
依 harness\\40-evolution.md §4「能用指令判定的,蒸餾成檢查」。

模式(第一個參數):
  pre  (PreToolUse, Write|Edit|Bash|PowerShell)
       R1 .cmd/.bat 寫入非 ASCII              -> exit 2 擋下(L328)
       R2 在中文路徑跑 Node 建置/遞迴刪除      -> additionalContext 提醒(L332)
       R3 寫入 D:\\雜 底下                     -> additionalContext 提醒(L302、L331)
       R4 動 41-lessons.md                    -> additionalContext 附下一個可用編號(L240)
       R11 git commit/push 會把 agent-logs 送進公開或判定不了的 repo -> exit 2 擋下
          (CLAUDE.md 第 9 條;判定在 agentlog_repo_guard.py)
  post (PostToolUse, Bash|PowerShell)
       R5 輸出出現 git 八進位跳脫檔名          -> additionalContext 提醒(L183)
       R6 輸出出現 0xC0000409 原生崩潰         -> additionalContext 提醒(L332)
  stop (Stop)
       R7 最終回覆寫「未查證」,但本回合沒做任何查證動作 -> exit 2 擋一次(L324、L326)
          (引號裡的「未查證」、條目標題如「L326 未查證就丟給你」不算)
       R8 本回合寫了 settings.json 或用了 update-config,卻沒查官方文件 -> exit 2 擋一次(L324)
       R9 最終回覆主要是英文(去掉程式碼、路徑、網址後中文比例過低)-> exit 2 擋一次(L353)
       R10 最終回覆用了使用者禁用的中文縮寫(清單同 vault 記憶
           tone-natural-taiwanese-complete-sentences;加引號在講詞本身的不算)-> exit 2 擋一次,
           可與 R7/R8/R9 的訊息合併成同一次擋下(L360)

任何例外一律放行(exit 0,不輸出)。只用標準庫。命中紀錄寫到同目錄 pitfall_guard.hits.jsonl
(環境變數 PITFALL_GUARD_HITS_LOG 可改寫路徑,測試用)。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HITS_LOG = (os.environ.get('PITFALL_GUARD_HITS_LOG')
            or os.path.join(HERE, 'pitfall_guard.hits.jsonl'))
LESSONS_FILES = (
    os.path.join(HERE, '..', 'harness', '41-lessons.md'),
    os.path.join(HERE, '..', 'harness', '41-lessons-archive.md'),
)

NON_ASCII = re.compile(r'[^\x00-\x7F]')
CMD_PATH = re.compile(r'\.(?:cmd|bat)$', re.IGNORECASE)
# Bash/PowerShell 指令寫入 .cmd/.bat:重導、Set-Content、Out-File、Add-Content、tee;
# cp/Copy-Item 不算(複製既有檔)
_CMD_TARGET = (r'(?:"([^"\r\n]*\.(?:cmd|bat))"'
               r'|\'([^\'\r\n]*\.(?:cmd|bat))\''
               r'|([^\s"\'|;&<>]*\.(?:cmd|bat))\b)')
SHELL_WRITE_CMD = re.compile(
    r'(?:(?<![02-9&=\-])>>?'
    r'|\b(?:Set-Content|Out-File|Add-Content)\b(?:\s+-(?:Path|FilePath|LiteralPath))?'
    r'|\btee\b(?:\s+-a)?)\s*' + _CMD_TARGET, re.IGNORECASE)
# Set-Content -Value ... -Path x.cmd(參數順序顛倒)
PS_PATH_PARAM = re.compile(r'-(?:Path|FilePath|LiteralPath)\s+' + _CMD_TARGET, re.IGNORECASE)
PS_WRITER = re.compile(r'\b(?:Set-Content|Out-File|Add-Content)\b', re.IGNORECASE)
# 段落以 && || ; 換行切開;管線 | 不切(管線前的內容就是要寫進去的東西)
SEGMENT_SPLIT = re.compile(r'&&|\|\||[;\r\n]')
HERESTRING_END = re.compile(r'^\s*[\'"]@')
NODE_BUILD = re.compile(
    r'\b(?:vite(?:\s+build)?|(?:npm|pnpm|yarn)\s+(?:run\s+)?build'
    r'|rmSync|cpSync|rimraf|del-cli)\b', re.IGNORECASE)
DZA_PATH = re.compile(r'(?:[Dd]:[\\/]+|/d/|Desktop[\\/]+)雜(?:[\\/]|$|[\s\'"])', re.IGNORECASE)
LESSON_TITLE_MENTION = re.compile(r'\bL\d{1,4}\b[^\n]{0,12}未查證')
# R8:本回合動到 settings.json 或用了 update-config skill
SETTINGS_PATH = re.compile(r'[\\/]settings(?:\.local)?\.json$', re.IGNORECASE)
DOCS_SOURCE = re.compile(
    r'claude-code-guide|code\.claude\.com|docs\.anthropic\.com|docs\.claude\.com', re.IGNORECASE)
LESSONS_TOUCH = re.compile(r'41-lessons\.md')
SHELL_APPEND = re.compile(
    r'>>|\b(?:Add-Content|Set-Content|Out-File|tee|AppendAllText|WriteAllText)\b', re.IGNORECASE)
# R9:最終回覆的語言。先去掉程式碼、連結、網址、路徑,再比中文字與英文字母
R9_STRIP = (
    re.compile(r'```.*?```', re.S),
    re.compile(r'`[^`\n]*`'),
    re.compile(r'\]\([^)]*\)'),
    re.compile(r'https?://\S+'),
    re.compile(r'[A-Za-z]:[\\/][^\s,,。)]*|(?:\.{0,2}/)?[\w.-]+(?:/[\w.-]+)+'),
)
CJK_CHAR = re.compile(r'[一-鿿]')
LATIN_CHAR = re.compile(r'[A-Za-z]')
R9_MIN_LATIN = 120    # 英文字母少於這個數(短句、純數字)不判定
R9_MAX_RATIO = 0.3    # 中文字 /(中文字 + 英文字母/5)低於這個值才擋;實測中文回覆多在 0.8 以上
# R10:禁用的中文縮寫 → 白話說法。清單與 vault 記憶 tone-natural-taiwanese-complete-sentences 一致,改一邊要同步另一邊
BANNED_ABBR = {
    '死碼': '沒有被使用的程式碼', '零呼叫': '沒有任何地方呼叫', '手算': '手動計算',
    '寫死': '直接寫成固定數字', '閃框': '閃爍邊框', '讀碼': '閱讀程式碼', '實測': '實際執行測試',
    '唯讀': '只讀取、不修改', '另案處理': '另外開一個任務處理', '全綠': '測試全部通過',
}
# 前後緊貼引號是在講這個詞本身(例如「不要寫『寫死』」),不算
ABBR_RE = re.compile(r'(?<![「"“`『])(' + '|'.join(BANNED_ABBR) + r')(?![」"”`』])')
LESSON_ID = re.compile(r'^## L(\d+)\b', re.MULTILINE)
GIT_OCTAL = re.compile(r'"[^"\n]*\\[23]\d\d\\\d{3}[^"\n]*"')
NATIVE_CRASH = re.compile(r'0xC0000409|3221226505|-1073740791', re.IGNORECASE)
# 加引號的「未查證」是在講規則字面,不算
UNVERIFIED = re.compile(r'(?<![「"“`『])未查證(?![」"”`』])')
# 寫了試過什麼,或明講碰不到、沒權限(依規則 5 屬誠實回報)
TRIED = re.compile(r'(?<![沒未還])(?:試過|查過)|碰不到|拿不到|沒有權限|無法存取|讀不到')
NODE_CMD = re.compile(r'\b(?:node|npm|npx|pnpm|yarn|vite)\b', re.IGNORECASE)
ONCE_RULES = ('L302', 'L332', 'L183')
# 算「有做查證」的工具:上網、讀文件的 agent、vault 搜尋、firecrawl skill
RESEARCH_TOOLS = re.compile(r'^(?:WebSearch|WebFetch|Agent|Task|mcp__qmd__.*|mcp__.*fetch.*)$')
RESEARCH_SKILLS = re.compile(r'research|firecrawl|defuddle', re.IGNORECASE)

MSG_CMD = ('pitfall-guard: .cmd/.bat 檔內容含非 ASCII 字元(中文註解或提示)。cmd.exe 用 cp950 讀檔,'
           'UTF-8 中文會被拆成指令執行,Big5 存檔則在非 950 主控台變亂碼(L328、L342)。\n'
           '修法:.cmd/.bat 只寫 ASCII(註解用英文);需要中文的邏輯放進 .py 或 .ps1(UTF-8 含 BOM),'
           '.cmd 只負責呼叫它。寫完用 cmd //c <檔> 實跑一次。')
MSG_NODE = ('pitfall-guard 提醒(L332):這個路徑含中文。Node 24 的 fs.rmSync/cpSync 遞迴刪除或複製'
            '在中文路徑會原生崩潰(exit 0xC0000409,常是無訊息結束),Vite 清 dist 也會中招。'
            '建置前先設 build.emptyOutDir=false 並自己用 fs.promises.rm 或 PowerShell Remove-Item 清 dist;'
            '崩潰時先查 exit code 做最小重現,不要一路換套件版本。')
MSG_DZA = ('pitfall-guard 提醒(L302、L331、L351):D:\\雜 與 C:\\Users\\USER\\Desktop\\雜 受 Windows Defender'
           '「受控資料夾存取」保護,python、pwsh、bash 工具(cp/mkdir)與 Write/Edit 工具寫入都會被擋,'
           '錯誤訊息是「找不到檔案」,不是路徑錯。不要做寫入測試、不要換工具重試(只會白試並留下空檔);'
           '讀取不受影響。Office 檔用 Word COM 的 SaveAs2/ExportAsFixedFormat 直接存到目的地(Office 受信任);'
           '其他檔先產生在工作資料夾,最後給使用者一條可直接貼上執行的 Copy-Item 指令,並說明是 Defender 擋的。')
MSG_LESSONS = ('pitfall-guard(L240):41-lessons.md 本體與封存檔目前最大編號是 L{cur},'
               '要追加新條目就用 L{nxt}。追加後 lessons-id-hook 會自動檢查重號。')
MSG_OCTAL = ('pitfall-guard 提醒(L183):git 輸出的中文檔名被轉成八進位跳脫(\\346\\226...)。'
             '修法:改用 git -c core.quotePath=false <原指令>,不要自己解碼跳脫字串。')
MSG_STOP = ('pitfall-guard(L324、L326):你的最終回覆寫了「未查證」,但這一回合沒有任何查證動作'
            '(沒有上網、沒有派 agent 查文件、沒有搜 vault),回覆裡也沒寫試過什麼。\n'
            '規則 5:自己查得到、讀得到、測得到的事,交給使用者之前先做完。'
            'Claude Code 設定與權限問題先派 claude-code-guide 查官方文件。'
            '查完把結果寫進回覆;真的查不到,就寫明試過什麼、為何查不到。')
MSG_SETTINGS = ('pitfall-guard(L324):這一回合動到了 settings.json(或用了 update-config),'
                '但沒有查 Claude Code 官方文件。權限規則優先序、defaultShell、hook 行為這類設定,'
                '印象常常是錯的。\n修法:先派 claude-code-guide(Agent 工具,subagent_type=claude-code-guide)'
                '查證你回覆裡講到的每一項設定行為,把文件依據寫進回覆;文件沒寫的明講,不要叫使用者先試。')
MSG_LANG = ('pitfall-guard(L353):你的最終回覆主要是英文。CLAUDE.md 鐵律 1:回覆一律用繁體中文'
            '(程式碼、路徑、指令、識別字維持原文)。\n修法:用繁體中文把整則回覆重寫一次,內容不變。')
ABBR_TAG = 'pitfall-guard(L360 縮寫)'
MSG_ABBR = (ABBR_TAG + ':最終回覆用了使用者禁用的中文縮寫(vault 記憶 '
            'tone-natural-taiwanese-complete-sentences):{pairs}。\n'
            '修法:改成白話完整說法,把整則回覆重寫一次,內容不變。')


def _out(event: str, context: str) -> None:
    """輸出只提醒不擋的 additionalContext JSON。"""
    payload = {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': context}}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
    sys.stdout.buffer.flush()


def _prune(state_dir: str, days: int = 7) -> None:
    """刪掉狀態資料夾裡超過 days 天沒更新的 .json(新 session 第一次寫狀態時順手做)。"""
    try:
        cutoff = time.time() - days * 86400
        for name in os.listdir(state_dir):
            p = os.path.join(state_dir, name)
            if name.endswith('.json') and os.path.getmtime(p) < cutoff:
                os.remove(p)
    except OSError:  # noqa: BLE001 -- 清舊狀態檔失敗只是少清一次,不影響判定
        pass


def _once_filter(session: str, msg: str) -> str:
    """同一 session 內,ONCE_RULES 裡的提醒只送一次;回傳過濾後的訊息(可能為空)。

    狀態檔放 %TEMP%\\pitfall_guard\\<session>.json;沒有 session id 或讀寫失敗就不過濾。
    """
    if not session:
        return msg
    import tempfile  # 只有要送提醒時才用到;放頂層會讓每次呼叫都多載入一串模組

    state_dir = os.path.join(tempfile.gettempdir(), 'pitfall_guard')
    state = os.path.join(state_dir, re.sub(r'[^\w-]', '_', session) + '.json')
    try:
        with open(state, encoding='utf-8') as fh:
            seen = set(json.load(fh))
    except (OSError, ValueError):
        seen = set()
        _prune(state_dir)
    kept: list[str] = []
    for part in msg.split('\n'):
        tags = {r for r in ONCE_RULES if '(' + r in part}
        if tags and tags <= seen:
            continue
        seen |= tags
        kept.append(part)
    try:
        os.makedirs(state_dir, exist_ok=True)
        with open(state, 'w', encoding='utf-8') as fh:
            json.dump(sorted(seen), fh)
    except OSError:  # noqa: BLE001 -- 狀態寫不進去最多重複提醒,hook 必須 fail-open
        pass
    return '\n'.join(kept)


def _block(message: str) -> int:
    """寫 stderr 並回傳 2(擋下)。"""
    sys.stderr.buffer.write((message + '\n').encode('utf-8'))
    sys.stderr.buffer.flush()
    return 2


def _log(rule: str, payload: dict, detail: str) -> None:
    """命中紀錄寫一行 jsonl;寫失敗不影響判定。"""
    try:
        rec = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'rule': rule,
               'session': str(payload.get('session_id', '')), 'detail': detail[:160]}
        with open(HITS_LOG, 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except OSError:  # noqa: BLE001 -- 命中紀錄寫入失敗不影響判定,hook 必須 fail-open
        pass


def next_lesson_id() -> tuple[int, int]:
    """掃 41-lessons 本體與封存檔,回傳(目前最大編號, 下一個編號)。"""
    cur = 0
    for path in LESSONS_FILES:
        try:
            with open(path, encoding='utf-8', errors='replace') as fh:
                ids = [int(m) for m in LESSON_ID.findall(fh.read())]
        except OSError:
            continue
        if ids:
            cur = max(cur, max(ids))
    return cur, cur + 1


def _write_text(tool: str, tin: dict) -> tuple[str, str]:
    """取出(目標路徑, 寫入內容);非寫檔工具回空字串。"""
    if tool == 'Write':
        return str(tin.get('file_path', '')), str(tin.get('content', ''))
    if tool == 'Edit':
        return str(tin.get('file_path', '')), str(tin.get('new_string', ''))
    return '', ''


def shell_writes_cjk_cmd(cmd: str) -> bool:
    """shell 指令是否把非 ASCII 內容寫進 .cmd/.bat。

    只看「重導向目標本身是 .cmd/.bat」的那一段:有 heredoc 就檢查 heredoc 內文,
    PowerShell here-string('@ | Set-Content x.cmd)檢查 here-string 內文;
    否則檢查同一段(以 && || ; 換行切開,管線不切)去掉目標路徑後的文字。
    """
    matches = list(SHELL_WRITE_CMD.finditer(cmd))
    matches += [m for m in PS_PATH_PARAM.finditer(cmd)
                if PS_WRITER.search(cmd[cmd.rfind('\n', 0, m.start()) + 1:m.start()])]
    for m in matches:
        target = next(g for g in m.groups() if g)
        line_start = cmd.rfind('\n', 0, m.start()) + 1
        line_end = cmd.find('\n', m.end())
        line = cmd[line_start:line_end if line_end >= 0 else len(cmd)]
        if '<<' in line and line_end >= 0:
            if NON_ASCII.search(cmd[line_end:]):
                return True
            continue
        if HERESTRING_END.match(line):
            start = max(cmd.rfind("@'", 0, line_start), cmd.rfind('@"', 0, line_start))
            if start >= 0 and NON_ASCII.search(cmd[start:line_start]):
                return True
        seg_start = max((x.end() for x in SEGMENT_SPLIT.finditer(cmd, 0, m.start())), default=0)
        nxt = SEGMENT_SPLIT.search(cmd, m.end())
        seg = cmd[seg_start:nxt.start() if nxt else len(cmd)].replace(target, '')
        if NON_ASCII.search(seg):
            return True
    return False


def agent_logs_leak(cmd: str, cwd: str) -> str | None:
    """R11:這條 git 指令會不會把 agent-logs 送進公開 repo;檢查本身出錯就放行。"""
    if 'git' not in cmd:
        return None
    try:
        import agentlog_repo_guard  # noqa: PLC0415 -- 只有 git 指令才載入
        return agentlog_repo_guard.check(cmd, cwd)
    except Exception:  # noqa: BLE001 -- 不影響同一支 hook 的其他檢查
        return None


def check_pre(payload: dict) -> tuple[str, str] | None:
    """PreToolUse 判定。回傳(動作, 訊息);動作是 block 或 context;不命中回 None。"""
    tool = str(payload.get('tool_name', ''))
    tin = payload.get('tool_input') if isinstance(payload.get('tool_input'), dict) else {}
    cmd = str(tin.get('command', ''))
    path, text = _write_text(tool, tin)
    cwd = str(payload.get('cwd', ''))

    # R1 .cmd/.bat 非 ASCII
    if path and CMD_PATH.search(path) and NON_ASCII.search(text):
        return 'block', MSG_CMD
    if cmd and shell_writes_cjk_cmd(cmd):
        return 'block', MSG_CMD
    # R11 agent-logs 不進公開 repo
    leak = agent_logs_leak(cmd, cwd)
    if leak:
        return 'block', leak

    notes: list[str] = []
    # R4 41-lessons 編號
    shell_appends = bool(LESSONS_TOUCH.search(cmd) and SHELL_APPEND.search(cmd))
    if (path and LESSONS_TOUCH.search(path)) or shell_appends:
        cur, nxt = next_lesson_id()
        if cur:
            notes.append(MSG_LESSONS.format(cur=cur, nxt=nxt))
    # R3 D:\雜
    if DZA_PATH.search(path + ' ' + cmd + ' '):
        notes.append(MSG_DZA)
    # R2 中文路徑 Node 建置
    if cmd and NODE_BUILD.search(cmd) and (NON_ASCII.search(cmd) or NON_ASCII.search(cwd)):
        notes.append(MSG_NODE)
    if notes:
        return 'context', '\n'.join(notes)
    return None


def _tool_output(payload: dict) -> str:
    """把 PostToolUse 的 tool_response 攤平成字串。"""
    resp = payload.get('tool_response')
    if isinstance(resp, str):
        return resp
    try:
        return json.dumps(resp, ensure_ascii=False)
    except (TypeError, ValueError):
        return ''


def check_post(payload: dict) -> str | None:
    """PostToolUse 判定。回傳提醒文字;不命中回 None。"""
    out = _tool_output(payload)
    tin = payload.get('tool_input') if isinstance(payload.get('tool_input'), dict) else {}
    cmd = str(tin.get('command', ''))
    notes: list[str] = []
    # json.dumps 會把反斜線加倍,先還原再比對
    flat = out.replace('\\\\', '\\')
    git_escaped = re.search(r'\bgit\b', cmd) and 'quotepath=false' not in cmd.lower()
    if git_escaped and GIT_OCTAL.search(flat):
        notes.append(MSG_OCTAL)
    if NODE_CMD.search(cmd) and NATIVE_CRASH.search(out):
        notes.append(MSG_NODE)
    return '\n'.join(notes) or None


def _turn_tools(transcript: str) -> list[tuple[str, dict]] | None:
    """本回合(最後一個真使用者訊息之後)的(工具名稱, 輸入);讀不到回 None。"""
    if not transcript or not os.path.isfile(transcript):
        return None
    sys.path.insert(0, HERE)
    import done_gate  # noqa: PLC0415  同目錄的完成閘,共用回合切分
    return list(done_gate.last_turn_events(transcript))


def _is_research(name: str, tin: dict) -> bool:
    """這次工具呼叫算不算查證動作。"""
    if RESEARCH_TOOLS.match(name):
        return True
    return name == 'Skill' and bool(RESEARCH_SKILLS.search(str(tin.get('skill', ''))))


def _touches_settings(tools: list[tuple[str, dict]]) -> bool:
    """本回合有沒有寫 settings.json,或載入 update-config skill。"""
    for name, tin in tools:
        tin = tin if isinstance(tin, dict) else {}
        if name in ('Write', 'Edit') and SETTINGS_PATH.search(str(tin.get('file_path', ''))):
            return True
        if name == 'Skill' and str(tin.get('skill', '')) == 'update-config':
            return True
    return False


def _consulted_docs(tools: list[tuple[str, dict]]) -> bool:
    """本回合有沒有查 Claude Code 官方文件(claude-code-guide、官方文件網址、上網搜尋)。"""
    for name, tin in tools:
        if name in ('WebSearch', 'WebFetch'):
            return True
        if DOCS_SOURCE.search(json.dumps(tin, ensure_ascii=False) if isinstance(tin, dict) else ''):
            return True
    return False


def mostly_english(text: str) -> bool:
    """去掉程式碼、連結、網址、路徑後,英文字母夠多且中文比例低於門檻(R9)。"""
    for rx in R9_STRIP:
        text = rx.sub(' ', text)
    cjk = len(CJK_CHAR.findall(text))
    latin = len(LATIN_CHAR.findall(text))
    if latin < R9_MIN_LATIN:
        return False
    # 英文一個字約 5 個字母,換算成「字」再和中文字比
    return cjk / (cjk + latin / 5) < R9_MAX_RATIO


def banned_abbr(text: str) -> list[str]:
    """回覆裡用到的禁用縮寫(去掉程式碼、連結、網址、路徑;依清單順序去重)(R10)。"""
    for rx in R9_STRIP:
        text = rx.sub(' ', text)
    found = {m.group(1) for m in ABBR_RE.finditer(text)}
    return [w for w in BANNED_ABBR if w in found]


def check_stop(payload: dict, tools: list[tuple[str, dict]] | None = None) -> str | None:
    """Stop 判定(R7、R8、R9、R10)。回傳擋下訊息;放行回 None。

    R10 的訊息接在 R7–R9 的訊息後面,同一次擋下一起改。
    """
    if payload.get('stop_hook_active') is True:
        return None
    text = str(payload.get('last_assistant_message', '') or '')
    msg = _check_stop_main(payload, text, tools)
    words = banned_abbr(text)
    if not words:
        return msg
    abbr = MSG_ABBR.format(pairs='、'.join(f'「{w}」改成「{BANNED_ABBR[w]}」' for w in words))
    return msg + '\n\n' + abbr if msg else abbr


def _check_stop_main(payload: dict, text: str, tools: list[tuple[str, dict]] | None) -> str | None:
    """R7、R8、R9。

    R7:回覆寫「未查證」但本回合沒有查證動作。
    R8:本回合動到 settings.json 或用了 update-config,卻沒查官方文件。
    R9:回覆主要是英文。
    """
    if mostly_english(text):
        return MSG_LANG
    if tools is None:
        tools = _turn_tools(str(payload.get('transcript_path', '')))
    if tools is None:
        return None
    if _touches_settings(tools) and not _consulted_docs(tools):
        return MSG_SETTINGS
    # 「L326 未查證就丟給你」是在講紀錄條目的標題,先拿掉再判斷
    text = LESSON_TITLE_MENTION.sub('', text)
    if not UNVERIFIED.search(text) or TRIED.search(text):
        return None
    if any(_is_research(name, tin if isinstance(tin, dict) else {}) for name, tin in tools):
        return None
    return MSG_STOP


def main() -> int:
    """進入點:依模式讀 stdin 事件;任何例外放行。"""
    try:
        mode = sys.argv[1] if len(sys.argv) > 1 else ''
        raw = sys.stdin.buffer.read().decode('utf-8', errors='replace')
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            return 0
        if mode == 'pre':
            hit = check_pre(payload)
            if hit is None:
                return 0
            action, msg = hit
            if action == 'block':
                _log('pre-block', payload, msg[:60])
                return _block(msg)
            msg = _once_filter(str(payload.get('session_id', '')), msg)
            if msg:
                _log('pre-context', payload, msg[:60])
                _out('PreToolUse', msg)
        elif mode == 'post':
            msg = check_post(payload)
            if msg:
                msg = _once_filter(str(payload.get('session_id', '')), msg)
            if msg:
                _log('post', payload, msg[:60])
                _out('PostToolUse', msg)
        elif mode == 'stop':
            msg = check_stop(payload)
            if msg:
                if ABBR_TAG in msg:
                    words = banned_abbr(str(payload.get('last_assistant_message', '') or ''))
                    _log('stop-abbr', payload, '、'.join(words))
                if not msg.startswith(ABBR_TAG):
                    _log('stop', payload, msg[:60])
                return _block(msg)
        return 0
    except Exception:  # noqa: BLE001  hook 一律 fail-open
        return 0


if __name__ == '__main__':
    sys.exit(main())
