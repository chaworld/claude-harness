"""char_integrity_hook.py -- PostToolUse hook (Write|Edit|Bash|PowerShell)。

(設計:docs\\designs\\2026-12-02-hook-python-改寫.md)。
把 41-lessons.md 裡「Windows 工具鏈偷改字元」那一族踩坑改寫成自動檢查:
  檔案面:行尾混雜、非法 UTF-8 / U+FFFD、控制字元、Edit/Write 內容沒逐字落檔、
          JS/TS 單反斜線路徑、不可見字元。
  指令面:heredoc/printf 寫檔含反斜線跳脫、大 heredoc、python -I 無 -X utf8 等。
有問題 -> 每個問題一行寫 stderr(UTF-8)並 exit 2;沒問題或自己出錯一律 exit 0(fail-open)。
正規表示式對應與 .NET 差異見 docs\\metrics\\char-integrity-regex-map-2026-12-02.md。
只用標準庫;單檔 >2MB、含 NUL 位元組或二進位副檔名一律跳過。
"""
import json
import os
import re
import sys

# .NET 的 \s 與 String.Trim() 認定的空白字元(Python 的 \s 還多了 \x1c-\x1f,所以不直接用)。
_WS_CP = (0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0x85, 0xA0, 0x1680, 0x2028, 0x2029, 0x202F,
          0x205F, 0x3000) + tuple(range(0x2000, 0x200B))
_WS_CHARS = ''.join(chr(c) for c in _WS_CP)
_WS = ''.join('\\x%02x' % c if c < 0x100 else '\\' + 'u%04x' % c for c in _WS_CP)
_S = '[' + _WS + ']'
_N = '[^' + _WS + ']'
_BOM = chr(0xFEFF)
_REPLACEMENT = chr(0xFFFD)

_MAX_BYTES = 2 * 1024 * 1024
_TAIL_CHARS = 4096
_HEREDOC_BIG_LINES = 100

_BINARY_EXT = frozenset((
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.ico', '.webp', '.pdf', '.zip', '.7z', '.gz',
    '.tar', '.rar', '.exe', '.dll', '.so', '.dylib', '.pyc', '.pyd', '.class', '.jar', '.docx',
    '.xlsx', '.pptx', '.woff', '.woff2', '.ttf', '.otf', '.mp3', '.mp4', '.mov', '.avi', '.wav',
    '.db', '.sqlite', '.bin', '.pkl', '.npy', '.onnx', '.pt', '.safetensors'))
_JS_EXT = frozenset(('.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx'))
_CODE_EXT = frozenset(('.py', '.ps1', '.psm1', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx',
                       '.json', '.sh'))
_STDLIB_NAMES = frozenset((
    'inspect', 'json', 're', 'os', 'sys', 'io', 'types', 'logging', 'random', 'string', 'ast',
    'code', 'copy', 'platform', 'select', 'socket', 'time', 'math', 'token', 'tokenize', 'signal',
    'queue', 'email', 'http', 'html', 'xml', 'csv', 'enum', 'typing', 'abc', 'array', 'calendar',
    'collections', 'dataclasses', 'datetime', 'decimal', 'difflib', 'glob', 'hashlib', 'heapq',
    'itertools', 'operator', 'pathlib', 'pickle', 'pprint', 'shutil', 'site', 'statistics',
    'struct', 'subprocess', 'tempfile', 'textwrap', 'threading', 'traceback', 'unittest',
    'urllib', 'uuid', 'zipfile', 'argparse', 'secrets', 'codecs', 'locale', 'unicodedata',
    'ctypes', 'multiprocessing', 'asyncio', 'configparser', 'contextlib', 'functools', 'base64'))

# 控制字元:1-8、11-12、14-26、28-31(不含 NUL;NUL 檔案先被跳過)
_RE_CONTROL = re.compile('[\x01-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f]')
# 不可見字元:U+00A0、200B-200F、2028-2029、202A-202E、2060、E000-E0FF
_RE_INVISIBLE = re.compile('['
                           + ''.join(chr(c) for c in (0xA0, 0x2028, 0x2029, 0x2060)) + chr(0x200B)
                           + '-' + chr(0x200F) + chr(0x202A) + '-' + chr(0x202E) + chr(0xE000) + '-'
                           + chr(0xE0FF) + ']')

# ---- 正規表示式(逐條對應 .ps1,對照表見 regex-map 文件) ----
_RE_MSYS_PATH = r'^/([A-Za-z])/(.*)$'
_RE_JS_WIN_PATH = r'''['"`][A-Za-z]:\\[^\\'"`\r\n]'''
_ABS = r'((?:[A-Za-z]:[\\/]|/[A-Za-z]/)[^' + _WS + r'''"'|;&<>)]+)'''
_WRITE_TARGET_PATTERNS = (
    r'(?<![0-9&<>])>>?' + _S + r'''*["']?''' + _ABS,
    r'(?i)\b(?:Out-File|Set-Content|Add-Content)\b[^|;\r\n]*?' + r'''["']?''' + _ABS,
    r'\btee\b(?:' + _S + r'+-a)?' + _S + r'''+["']?''' + _ABS,
)
# 沒加引號的 heredoc 裡 bash 會把 \\ 收成 \;\$、\` 是刻意跳脫,行尾 \ 接行在 Python 與 shell 語意相同,不提醒
_RE_BASH_ESC = r'\\\\'
_RE_CAT_TARGET = r'(?<![0-9&<>])>(?![>&])' + _S + r'''*["']?''' + _ABS
_RE_WRITE_REDIRECT = r'(?<![0-9&])>{1,2}(?!&)|\btee\b'
_RE_INTERPRETER = (r'(?<![\w.-])(?:python[\d.]*|py|node|perl|ruby|pwsh|powershell)'
                   r'(?:\.exe)?\b')
# 第 1 組:定界符前的反斜線(<<\EOF);第 2 組:引號;第 3 組:定界符。前兩組任一有值 = bash 原樣保留內文
_RE_HEREDOC = r'''(?<!<)<<(?!<)-?[ \t]*(\\?)(['"]?)([A-Za-z_][A-Za-z0-9_]*)\2'''
_RE_NON_ASCII = r'[^\x00-\x7F]'
_RE_UTF8_FLAG = '-X' + _S + '*utf8'
_RE_LINE_SPLIT = r'\r?\n'
_RE_PY_STDIN_HEREDOC = '(?i)python' + _N + '*' + _S + '+(?:-' + _N + '*' + _S + '+)*<<'
_RE_ECHO_E = r'\b(?:printf|echo' + _S + r'+-[a-zA-Z]*e)\b'
_RE_ECHO_ESC = r'\\\\|\\[uUx][0-9A-Fa-f]|[A-Za-z]:\\'
_RE_BG_SUBSHELL = (r'(?m)[A-Za-z_]\w*=[^;&|\r\n]*&&.*\)' + _S + r'*&(?!&)' + _S + r'*\(')
_RE_DOUBLE_BS_DRIVE = r'[A-Za-z]:\\\\'
_RE_DOUBLE_BS_UNC = r'(?<![\\\w])\\\\[\w$.-]+\\[\w$]'
_RE_PY_DASH_I = (r'(?<![\w.-])python[\d.]*(?:\.exe)?' + _S + '+(?:-' + _N + '+' + _S
                 + '+)*?-I(?=' + _S + '|$)')
_RE_HEREDOC_OP = '<<'
_RE_FORM_FILE = '-F' + _S + '+-' + _S + r'''+@['"]'''
_RE_GREP_C_CR = ('grep' + _S + '+-[A-Za-z]*c[A-Za-z]*' + _S + r'''+\$?['"]\\r''')
_RE_OUT_STRING = '(?i)Out-String'
_RE_EOL_WORDS = (r'(?i)`r(?![A-Za-z0-9_])|\\r(?![A-Za-z0-9_])|\[char\]' + _S
                 + r'*13|0x0d|\bcrlf\b|\beol\b')
_RE_PY_WORD = r'(?i)\b(?:python|py)\b'
_RE_WRITE_TEXT = r'\.write_text\('
_RE_OPEN_WRITE = r'''open\([^)]*['"][wa]t?\+?['"]'''
_RE_NEWLINE_ARG = 'newline' + _S + '*='
_RE_AGENT_LOGS = r'grep[^|\r\n]*\^agent-logs'
_RE_QUOTE_PATH = 'quotePath'
_RE_PS_ASSIGN = r'\$([A-Za-z_]\w*)' + _S + r'*(?:\+|-)?=(?!=)'
_RE_PS_FUNC = r'(?i)\bfunction' + _S + '+[A-Za-z]' + _S + '*[({]'

# ---- 訊息(逐字沿用 .ps1) ----
_MSG_EOL = ('這次寫入的行尾與檔案其餘部分不一致(CRLF 與單獨 LF 並存)。'
            '修法:用 Write 工具以單一行尾重寫;用 Python 寫檔要 newline 參數指定,'
            '並用位元組計數確認。(L98,L178)')
_MSG_BAD_UTF8 = ('不是合法 UTF-8(疑似被當 Big5/其他碼頁寫入而亂碼)。'
                 '修法:用 Write 工具以 UTF-8 重寫,中文腳本先落檔再執行並指定 UTF-8。(L62,L149)')
_MSG_FFFD = ('含 U+FFFD 替代字元(內容在寫入過程被轉壞)。'
             '修法:重讀來源後用 Write 工具整檔重寫,別經 shell 管線。(L62,L149)')
_MSG_CONTROL = ('含控制字元(例如 Windows 路徑的反斜線被 printf/echo 當跳脫序列吃掉)。'
                '修法:改用 Write 工具整檔寫入,路徑用正斜線或確認反斜線完整。(L143)')
_MSG_JS_PATH = ('JS/TS 字串裡的 Windows 路徑用了單反斜線(會被當跳脫字元吃掉)。'
                '修法:改正斜線或寫成雙反斜線,並讓測試斷言實際傳出的 argv。(L93)')
_MSG_INVISIBLE = ('程式碼檔含不可見/私用區字元(可能是 JSON 層把跳脫序列解碼成真字元寫入)。'
                  '修法:要留下跳脫序列就在參數裡寫成雙反斜線加 u 與碼位,'
                  '寫完 Grep 讀回確認。(L149,L167)')
_MSG_HEREDOC_UNQUOTED = ('定界符沒加引號的 heredoc 內有雙反斜線:bash 會把 \\\\ 變成單一個 \\,'
                         '路徑與 regex 會變形。'
                         "修法:定界符加單引號(<<'EOF'),或改用 Write 工具落檔。(L117,L245)")
_MSG_HEREDOC_MISMATCH = ('heredoc 寫出的檔案內容和指令裡的不一樣'
                         '(寫入失敗,或反斜線、特殊字元被改寫)。'
                         '修法:改用 Write 工具重寫,寫完讀回比對。(L117,L245)')
_MSG_PY_STDIN_CJK = ('python 從 stdin heredoc 讀含中文的原始碼(Windows 會當 Big5 解讀而語法錯)。'
                     '修法:先用 Write 落檔,再用 python -X utf8 檔案 執行。(L62)')
_MSG_PRINTF = ('printf/echo -e 寫檔且內容含反斜線(\\U、\\b、\\f 等會被當跳脫序列吃掉)。'
               '修法:改用 Write 工具整檔寫入,或路徑用正斜線。(L143,L245)')
_MSG_BG_SUBSHELL = ('變數賦值用 && 串到第一個背景子 shell 前面,'
                    '賦值會被併進背景工作,後面的子 shell 拿到空變數(exit 127)。'
                    '修法:賦值改用 ; 或換行分隔。(L152)')
_MSG_DOUBLE_BS = ('Bash 指令在雙引號裡或沒加引號的地方寫了雙反斜線路徑或 UNC,'
                  'bash 會把 \\\\ 變成 \\ 再交給程式。'
                  '修法:要原樣保留就用單引號包住,或改用正斜線。(L245)')
_MSG_PY_DASH_I = ('python -I 會忽略 PYTHONUTF8/PYTHONIOENCODING,中文來源或輸出在 cp950 下會亂碼。'
                  '修法:加 -X utf8(例如 python -X utf8 -I ...)。(L62,L117)')
_MSG_FORM_FILE = ('PowerShell 的 here-string 接在 -F - 後面會被當位置參數(git 當成 pathspec)。'
                  '修法:訊息先 Write 到檔案再 git commit -F 檔案,'
                  '或用 here-string 管線 | git commit -F -。(L92,L135)')
_MSG_EOL_MEASURE = ('用 grep -c 或 Out-String 量行尾不可靠'
                    '(Git Bash grep 量不到 CR;PowerShell 字串管線會自己造出 CRLF)。'
                    '修法:用 tr -cd 的位元組計數或 git ls-files --eol。(L50,L171,L175)')
_MSG_WRITE_TEXT = ('Python 文字模式寫檔沒指定 newline,Windows 會把 LF 檔整份改成 CRLF。'
                   '修法:open(path, "w", encoding="utf-8", newline="\\n") '
                   '或改用 Write/Edit 工具。(L178)')
_MSG_AGENT_LOGS = ('用行首錨定的 grep 找 agent-logs 路徑,中文檔名被 git 加引號後計數會變 0。'
                   "修法:git -c core.quotePath=false ... | grep 'agent-logs/'(不錨定行首)。(L183)")
_MSG_PS_FUNC = ('PowerShell 單字母函式名會被內建 alias(h、r 等)蓋掉。'
                '修法:函式名用 Verb-Noun 或語意完整的名稱。(L123)')
_MSG_EDIT_NOT_VERBATIM = ('Edit 的 new_string 沒有逐字出現在檔案裡'
                          '(反斜線、結尾空白或特殊字元被工具吃掉/改寫)。'
                          '修法:Grep 讀回該段,依實際內容用 Edit 補正;'
                          'new_string 別以空白結尾,含反斜線的內容改用 Write。(L106,L93,L245,L79)')
_MSG_WRITE_NOT_VERBATIM = ('Write 的 content 沒有逐字落檔(內容被截斷或字元被改寫)。'
                           '修法:讀回檔案與來源比對,依差異用 Write 重寫。(L106,L245,L79)')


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


def _jstr(obj: object, key: str) -> str:
    """取 JSON 物件的字串欄位;不是物件或欄位不是字串就回空字串。

    Args:
        obj: 解析後的 JSON 值。
        key: 欄位名稱(精確比對)。

    Returns:
        欄位字串,否則 ''。
    """
    if isinstance(obj, dict):
        value = obj.get(key)
        if isinstance(value, str):
            return value
    return ''


def _is_rooted(path: str) -> bool:
    """等同 .NET Path.IsPathRooted(Windows):開頭是 \\ 或 /,或是「字母加冒號」。"""
    if path[:1] in ('\\', '/') and path:
        return True
    return len(path) >= 2 and path[1] == ':' and ('A' <= path[0] <= 'Z' or 'a' <= path[0] <= 'z')


def _get_extension(path: str) -> str:
    """等同 .NET Path.GetExtension 並轉小寫;結尾是點或沒有點都回空字串。"""
    for i in range(len(path) - 1, -1, -1):
        ch = path[i]
        if ch == '.':
            return '' if i == len(path) - 1 else path[i:].lower()
        if ch in '\\/':
            break
    return ''


def _file_stem(path: str) -> str:
    """等同 .NET Path.GetFileNameWithoutExtension 並轉小寫。"""
    name = path[max(path.rfind('\\'), path.rfind('/')) + 1:]
    dot = name.rfind('.')
    return (name if dot < 0 else name[:dot]).lower()


def _resolve_target_path(path: str, cwd: str) -> str | None:
    """把工具給的路徑轉成絕對路徑;空值或無 cwd 的相對路徑回 None。

    Args:
        path: 原始路徑(可能帶引號、可能是 /c/... 形式)。
        cwd: 事件裡的工作目錄。

    Returns:
        絕對路徑或 None。
    """
    if not path:
        return None
    resolved = path.strip(_WS_CHARS).strip('"\'')
    match = re.search(_RE_MSYS_PATH, resolved, re.IGNORECASE)
    if match:
        resolved = match.group(1).upper() + ':\\' + re.sub('/', r'\\', match.group(2),
                                                           flags=re.IGNORECASE)
    if not _is_rooted(resolved):
        if not cwd:
            return None
        resolved = cwd + resolved if cwd[-1:] in ('\\', '/') else cwd + '\\' + resolved
    return resolved


def _outside_single_quotes(text: str) -> str:
    """拿掉 bash 單引號字串的內容(bash 原樣保留它們);雙引號裡的單引號是普通字元,留著。

    Args:
        text: 指令文字。

    Returns:
        去掉單引號字串後的文字;反斜線跳脫的兩個字元原樣保留。
    """
    out: list[str] = []
    quote = ''
    i = 0
    while i < len(text):
        ch = text[i]
        if quote == "'":
            quote = '' if ch == "'" else quote
            i += 1
            continue
        if ch == '\\' and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
            continue
        if ch == "'" and not quote:
            quote = "'"
        else:
            if ch == '"':
                quote = '' if quote == '"' else '"'
            out.append(ch)
        i += 1
    return ''.join(out)


def _eol_counts(text: str) -> tuple[int, int]:
    """回傳 (CRLF 數, 單獨 LF 數);單獨 LF 等同 (?<!\\r)\\n 的比對數。"""
    crlf = text.count('\r\n')
    return crlf, text.count('\n') - crlf


class _Checker:
    """收集檢查結果的容器:問題清單、檔案快取、已檢查行尾的路徑。"""

    def __init__(self) -> None:
        """建立空的檢查狀態。"""
        self.issues: list[str] = []
        self.text_cache: dict[str, str | None] = {}
        self.eol_done: set[str] = set()

    def add_issue(self, where: str, message: str) -> None:
        """記一筆問題。"""
        self.issues.append('[char-integrity] ' + where + ' : ' + message)

    def test_eol_region(self, region: str, rest: str, where: str) -> None:
        """只報「這次動作造成的」行尾不一致。

        Args:
            region: 新動到的文字。
            rest: 其餘文字;沒有行尾時只看 region 自己是否混雜。
            where: 回報用的位置字串。
        """
        reg_crlf, reg_lf = _eol_counts(region)
        rest_crlf, rest_lf = _eol_counts(rest)
        if rest_crlf + rest_lf > 0:
            bad = reg_lf if rest_crlf > rest_lf else reg_crlf
        else:
            bad = 1 if (reg_crlf > 0 and reg_lf > 0) else 0
        if bad > 0:
            self.add_issue(where, _MSG_EOL)

    def test_target_file(self, path: str) -> str | None:
        """讀並檢查一個檔案;回傳去 BOM 的文字,跳過或讀不了回 None。同一路徑只檢查一次。"""
        if not path:
            return None
        key = path.lower()  # PowerShell hashtable 的鍵不分大小寫
        if key in self.text_cache:
            return self.text_cache[key]
        self.text_cache[key] = None
        if not os.path.isfile(path):
            return None
        ext = _get_extension(path)
        if ext in _BINARY_EXT or os.path.getsize(path) > _MAX_BYTES:
            return None
        with open(path, 'rb') as handle:
            data = handle.read()
        if b'\x00' in data:
            return None
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            self.add_issue(path, _MSG_BAD_UTF8)
            return None
        if text[:1] == _BOM:
            text = text[1:]
        self.text_cache[key] = text
        if _REPLACEMENT in text:
            self.add_issue(path, _MSG_FFFD)
        if _RE_CONTROL.search(text):
            self.add_issue(path, _MSG_CONTROL)
        if ext in _JS_EXT and re.search(_RE_JS_WIN_PATH, text):
            self.add_issue(path, _MSG_JS_PATH)
        if ext in _CODE_EXT and _RE_INVISIBLE.search(text):
            self.add_issue(path, _MSG_INVISIBLE)
        return text

    def test_stdlib_name(self, path: str, where: str) -> None:
        """腳本檔名與標準庫同名時記一筆問題。"""
        if not path or _get_extension(path) != '.py':
            return
        name = _file_stem(path)
        if name in _STDLIB_NAMES:
            self.add_issue(where, '腳本檔名與 Python 標準庫模組同名(' + name + '.py),'
                           '從該目錄跑 python 會蓋掉標準庫。修法:臨時腳本加前綴,如 _probe_'
                           + name + '.py。(L79)')

    def check_command(self, tool_l: str, cmd: str, cwd: str) -> None:
        """檢查 Bash/PowerShell 指令字串與它明確寫出的檔案。

        Args:
            tool_l: 小寫的工具名('bash' 或 'powershell')。
            cmd: 指令字串。
            cwd: 事件裡的工作目錄。
        """
        is_bash = tool_l == 'bash'
        has_non_ascii = re.search(_RE_NON_ASCII, cmd) is not None
        has_utf8_flag = re.search(_RE_UTF8_FLAG, cmd) is not None
        lines = re.split(_RE_LINE_SPLIT, cmd, flags=re.IGNORECASE)
        outside: list[str] = []
        i = 0
        while i < len(lines):
            match = re.search(_RE_HEREDOC, lines[i])
            outside.append(lines[i])
            if not match:
                i += 1
                continue
            mark = match.group(3).lower()  # PowerShell -ne 不分大小寫
            head = lines[i]
            body: list[str] = []
            j = i + 1
            while j < len(lines) and lines[j].strip(_WS_CHARS).lower() != mark:
                body.append(lines[j])
                j += 1
            body_text = '\n'.join(body)
            writes = re.search(_RE_WRITE_REDIRECT, head) is not None
            runs = re.search(_RE_INTERPRETER, head) is not None
            quoted = bool(match.group(1) or match.group(2))  # 加引號或反斜線:bash 原樣保留內文
            if (is_bash and not quoted and (writes or runs)
                    and re.search(_RE_BASH_ESC, body_text)):
                self.add_issue('指令', _MSG_HEREDOC_UNQUOTED)
            if is_bash and quoted and writes and '<<-' not in match.group(0):
                self._compare_heredoc_file(head, body_text, '\n'.join(lines[j + 1:]), cwd)
            if is_bash and writes and len(body) > _HEREDOC_BIG_LINES:
                self.add_issue('指令', 'heredoc 一次寫入 ' + str(len(body)) + ' 行'
                               '(大體積 heredoc 易被引號解析炸掉)。'
                               '修法:超過約 100 行的檔案改用 Write 工具。(L66)')
            if (re.search(_RE_PY_STDIN_HEREDOC, head) and re.search(_RE_NON_ASCII, body_text)
                    and not has_utf8_flag):
                self.add_issue('指令', _MSG_PY_STDIN_CJK)
            i = j + 1

        if is_bash:
            for line in outside:
                if (re.search(_RE_ECHO_E, line) and re.search(_RE_WRITE_REDIRECT, line)
                        and re.search(_RE_ECHO_ESC, line)):
                    self.add_issue('指令', _MSG_PRINTF)
                    break
            if '&&' in cmd and re.search(_RE_BG_SUBSHELL, cmd):
                self.add_issue('指令', _MSG_BG_SUBSHELL)
            outside_text = _outside_single_quotes('\n'.join(outside))
            if (re.search(_RE_DOUBLE_BS_DRIVE, outside_text)
                    or re.search(_RE_DOUBLE_BS_UNC, outside_text)):
                self.add_issue('指令', _MSG_DOUBLE_BS)

        if (re.search(_RE_PY_DASH_I, cmd) and not has_utf8_flag
                and (has_non_ascii or re.search(_RE_HEREDOC_OP, cmd))):
            self.add_issue('指令', _MSG_PY_DASH_I)
        if re.search(_RE_FORM_FILE, cmd):
            self.add_issue('指令', _MSG_FORM_FILE)
        if re.search(_RE_GREP_C_CR, cmd) or (
                re.search(_RE_OUT_STRING, cmd, re.IGNORECASE)
                and re.search(_RE_EOL_WORDS, cmd)):
            self.add_issue('指令', _MSG_EOL_MEASURE)
        if (re.search(_RE_PY_WORD, cmd)
                and (re.search(_RE_WRITE_TEXT, cmd) or re.search(_RE_OPEN_WRITE, cmd))
                and not re.search(_RE_NEWLINE_ARG, cmd)):
            self.add_issue('指令', _MSG_WRITE_TEXT)
        if re.search(_RE_AGENT_LOGS, cmd) and not re.search(_RE_QUOTE_PATH, cmd):
            self.add_issue('指令', _MSG_AGENT_LOGS)
        if tool_l == 'powershell':
            self._check_powershell(cmd)

        for target in self._write_targets(cmd):
            resolved = _resolve_target_path(target, cwd)
            if not resolved:
                continue
            self.test_stdlib_name(resolved, '指令寫出的檔案')
            target_text = self.test_target_file(resolved)
            if target_text is not None and resolved not in self.eol_done:
                self.eol_done.add(resolved)
                cut = max(0, len(target_text) - _TAIL_CHARS)
                if cut > 0:
                    nl_at = target_text.find('\n', cut)
                    cut = len(target_text) if nl_at < 0 else nl_at + 1
                self.test_eol_region(target_text[cut:], target_text[:cut], resolved)

    def _compare_heredoc_file(self, head: str, body: str, after: str, cwd: str) -> None:
        """加引號的 `cat > 檔 <<'X'` 執行後,比對檔案內容與 heredoc 內文,不同才提醒。

        只處理指令頭有 cat、恰好一個寫到絕對路徑的 >、沒有 >> 與 tee 的情況。
        目標路徑在 heredoc 之後又出現(可能被後面的指令改掉)或讀不到檔時不比對。

        Args:
            head: heredoc 開頭那一行。
            body: heredoc 內文(行之間用 \\n 接起)。
            after: heredoc 結尾之後的指令文字。
            cwd: 事件裡的工作目錄。
        """
        if not re.search(r'\bcat\b', head) or re.search(r'>>|\btee\b', head):
            return
        targets = re.findall(_RE_CAT_TARGET, head)
        if len(targets) != 1 or targets[0] in after:
            return
        path = _resolve_target_path(targets[0], cwd)
        text = self.test_target_file(path) if path else None
        if text is None:
            return
        written = text.replace('\r\n', '\n')
        if written.endswith('\n'):
            written = written[:-1]
        if written != body.replace('\r\n', '\n'):
            self.add_issue('指令', _MSG_HEREDOC_MISMATCH)

    def _check_powershell(self, cmd: str) -> None:
        """PowerShell 專屬檢查:變數名只差大小寫、單字母函式名。"""
        names: dict[str, list[str]] = {}
        for match in re.finditer(_RE_PS_ASSIGN, cmd):
            name = match.group(1)
            variants = names.setdefault(name.lower(), [])
            if name not in variants:
                variants.append(name)
        for variants in names.values():
            if len(variants) > 1:
                self.add_issue('指令', 'PowerShell 變數名只差大小寫(' + ' / '.join(variants)
                               + '),其實是同一個變數會互相覆蓋。'
                               '修法:用語意完整且唯一的變數名。(L123)')
                break
        if re.search(_RE_PS_FUNC, cmd, re.IGNORECASE):
            self.add_issue('指令', _MSG_PS_FUNC)

    @staticmethod
    def _write_targets(cmd: str) -> list[str]:
        """找出指令明確寫出的絕對路徑(重導向、Out-File 類、tee)。"""
        found: list[str] = []
        for pattern in _WRITE_TARGET_PATTERNS:
            for match in re.finditer(pattern, cmd):
                found.append(match.group(1))
        return found

    def check_edit(self, path: str, text: str, tool_input: object) -> None:
        """Edit:檢查 new_string 落檔的行尾與逐字性。"""
        raw_new = _jstr(tool_input, 'new_string')
        new_string = raw_new.replace('\r\n', '\n')
        norm_file = text.replace('\r\n', '\n')
        if raw_new:
            at = text.find(raw_new)
            length = len(raw_new)
            if at < 0:
                crlf_new = new_string.replace('\n', '\r\n')
                at = text.find(crlf_new)
                length = len(crlf_new)
            if at >= 0:
                start = text.rfind('\n', 0, max(at - 1, 0) + 1) + 1
                if at == 0:
                    start = 0
                end = text.find('\n', at + length)
                end = len(text) if end < 0 else end + 1
                self.test_eol_region(text[start:end], text[:start] + text[end:], path)
        if new_string and new_string not in norm_file:
            self.add_issue(path, _MSG_EDIT_NOT_VERBATIM)

    def check_write(self, path: str, text: str, tool_input: object) -> None:
        """Write:檢查 content 的行尾與是否逐字落檔(容許檔案開頭多一個 BOM)。"""
        raw_content = _jstr(tool_input, 'content')
        if raw_content[:1] == _BOM:
            raw_content = raw_content[1:]
        self.test_eol_region(raw_content, '', path)
        content = raw_content.replace('\r\n', '\n')
        if content and not text.replace('\r\n', '\n').startswith(content):
            self.add_issue(path, _MSG_WRITE_NOT_VERBATIM)


def _run(payload: object) -> int:
    """依事件內容執行檢查,回傳 hook 結束代碼(2 = 有問題,0 = 放行)。"""
    if not isinstance(payload, dict):
        return 0
    tool_l = _jstr(payload, 'tool_name').lower()  # PowerShell -eq 不分大小寫
    if tool_l not in ('write', 'edit', 'bash', 'powershell'):
        return 0
    tool_input = payload.get('tool_input')
    if not isinstance(tool_input, dict):
        return 0
    cwd = _jstr(payload, 'cwd')
    checker = _Checker()
    if tool_l in ('write', 'edit'):
        path = _resolve_target_path(_jstr(tool_input, 'file_path'), cwd)
        if path:
            text = checker.test_target_file(path)
            if text is not None:
                if tool_l == 'edit':
                    checker.check_edit(path, text, tool_input)
                else:
                    checker.check_write(path, text, tool_input)
            if tool_l == 'write':
                checker.test_stdlib_name(path, path)
    else:
        command = _jstr(tool_input, 'command')
        if command:
            checker.check_command(tool_l, command, cwd)
    if checker.issues:
        sys.stderr.buffer.write(_utf8('\n'.join(checker.issues) + '\n'))
        sys.stderr.buffer.flush()
        return 2
    return 0


def main() -> int:
    """hook 進入點:讀 stdin 的事件 JSON;任何例外一律放行(exit 0)。"""
    try:
        raw = sys.stdin.buffer.read().decode('utf-8', errors='replace')
        if raw[:1] == _BOM:
            raw = raw[1:]
        if not raw.strip(_WS_CHARS):
            return 0
        return _run(json.loads(raw))
    except Exception:  # noqa: BLE001 -- 設計規定 fail-open:出錯就放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
