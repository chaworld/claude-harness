"""secret_guard.py -- PreToolUse hook (Bash|PowerShell|Grep)。

擋下「會把 secret 的值或片段印到工具輸出」的指令形狀(cut / head -c / grep -o / sed -n /
awk print / base64 -d / .Substring() / [0..N] 切片 / echo 變數 / printenv / env 傾印等)。
設計:docs\\designs\\2026-12-02-hook-python-改寫.md。

失敗模式:空 stdin、壞 JSON、未預期例外一律 exit 0。
效能:正規表示式只做語意不變的最佳化(先看關鍵字是否出現、依 | 與換行切段、
以「最左一個起點」取代逐一起點的回溯),不截斷輸入。
"""
from __future__ import annotations

import json
import re
import sys

TYPE_CHECKING = False  # 型別檢查器會當成 True;執行時不載入 typing(省啟動時間)
if TYPE_CHECKING:
    from typing import Any

_I = re.IGNORECASE

# --- 對應 secret-guard.ps1 33 行 secretFileRx -------------------------------------------
SECRET_FILE_RX = re.compile(
    r'(\.env\b|\benv\.local\b|secrets?\.(json|ya?ml|txt)\b|credentials(\.json)?\b|\.pem\b'
    r'|id_rsa\b|id_ed25519\b|\.pgpass\b|\.npmrc\b|\.aws[\\/]credentials\b'
    r'|\.docker[\\/]config\.json\b|\.git-credentials\b)',
    _I,
)

# --- 對應 36 行 secretNameRx(內嵌進 50、73 行的樣式)-------------------------------------
SECRET_NAME = (
    r'(API[_-]?KEY|SECRET|TOKEN|PASSWD|PASSWORD|CREDENTIAL|PRIVATE[_-]?KEY|ACCESS[_-]?KEY)'
)

# --- 對應 50 行 secretVarRx ----------------------------------------------------------
SECRET_VAR_PATTERN = r'\$\{?(env:)?\w*' + SECRET_NAME + r'\w*\}?'
SECRET_VAR_RX = re.compile(SECRET_VAR_PATTERN, _I)

# --- 對應 46 行 revealingCmdRx:11 個選項拆成獨立樣式,任一命中即命中(與 | 交替等價)-----
CUT_RX = re.compile(r'\bcut\b', _I)
HEAD_C_RX = re.compile(r'head\s+-c', _I)
GREP_RX = re.compile(r'grep', _I)  # grep[^\|\r\n]*(...) 的起點,後半段在 _grep_only 做
GREP_ONLY_RX = re.compile(r'-o\b|--only-matching', _I)
SED_N_RX = re.compile(r'sed\s+-n', _I)
AWK_RX = re.compile(r'awk', _I)  # awk[^\|\r\n]*\{[^\}]*print 的起點,後半段在 _awk_print 做
PRINT_RX = re.compile(r'print', _I)
BASE64_RX = re.compile(r'base64\s+(-d|--decode|-D)\b', _I)
XXD_RX = re.compile(r'xxd\s', _I)
STRINGS_RX = re.compile(r'strings\s', _I)
SUBSTRING_RX = re.compile(r'\.Substring\s*\(', _I)  # .ps1 另有 .SubString 一條,忽略大小寫後相同
SLICE_RX = re.compile(r'\[\s*\d+\s*(\.\.|,)\s*\d+\s*\]', _I)
REPLACE_RX = re.compile(r'-replace\b', _I)

# --- 對應 59 行 echoRx 的動詞部分(後半 [^\|\r\n]*secretVarRx 在 _echo_secret_var 做)--------
ECHO_VERB_RX = re.compile(r'\b(echo|printf|Write-Host|Write-Output)\b', _I)

# --- 對應 68、72、73 行 -----------------------------------------------------------------
PRINTENV_RX = re.compile(r'\bprintenv\b', _I)
ENV_BARE_RX = re.compile(r'(?<!\.)\benv\b\s*(\||$)', _I)
GCI_ENV_RX = re.compile(r'\b(Get-ChildItem|gci|dir)\s+Env:', _I)
GETENV_RX = re.compile(
    r'\[(System\.)?Environment\]::GetEnvironmentVariable\s*\(\s*[`\'"]?\w*' + SECRET_NAME, _I
)

# 預篩用的關鍵字樣式(必要條件,沒有出現就不可能命中對應樣式)
ENV_HINT_RX = re.compile(r'env', _I)
GETENV_HINT_RX = re.compile(r'GetEnvironmentVariable', _I)

# --- 對應 78、87 行 switch -Regex(PowerShell 的 switch -Regex 不分大小寫)----------------
TOOL_SHELL_RX = re.compile(r'^(Bash|PowerShell)$', _I)
TOOL_GREP_RX = re.compile(r'^Grep$', _I)

SEGMENT_SEP_RX = re.compile(r'[|\r\n]')

BASH_BLOCK_MSG = (
    "BLOCKED by secret-guard: this command shape (cut/head -c/grep -o/sed -n/awk print/"
    "base64 -d/.Substring()/[0..N] slicing against a secret-like file or variable, or "
    "echoing/printenv/env-dumping a *_API_KEY/*_SECRET/*_TOKEN-style var) prints a secret "
    "VALUE into this tool's own output, which is a leak even if you don't repeat it in your "
    "final report (see harness\\41-lessons.md L42). Use a boolean-only check instead, e.g.: "
    "grep -qF \"$SECRET\" file && echo MATCH || echo NOMATCH   (or grep -c for a count, or "
    "[ -n \"$VAR\" ] for presence). If you only need to confirm presence/absence, never "
    "print the value or a slice of it."
)
GREP_BLOCK_MSG = (
    "BLOCKED by secret-guard: Grep against a secret-like file ('{target}') with "
    "output_mode=content or -o=true returns the matching line/fragment (i.e. the secret "
    "value) in the tool result. Use output_mode: 'files_with_matches' or 'count' instead "
    "if you only need to confirm a match exists."
)


def _segment_end(text: str, pos: int) -> int:
    """回傳 pos 之後第一個 `|`、CR、LF 的位置;沒有就回傳字串長度。

    Args:
        text: 整段指令。
        pos: 起算位置。

    Returns:
        該段(以 `|`、`\\r`、`\\n` 為界)的結束位置。
    """
    m = SEGMENT_SEP_RX.search(text, pos)
    return m.start() if m else len(text)


def _grep_only(cmd: str) -> bool:
    """等價於 `grep[^\\|\\r\\n]*(-o\\b|--only-matching)`。

    每段只需看最左的 grep:之後的 grep 其後綴是它的子集。

    Args:
        cmd: 整段指令。

    Returns:
        任一段內 grep 之後出現 -o 或 --only-matching 則為 True。
    """
    skip = 0
    for m in GREP_RX.finditer(cmd):
        if m.start() < skip:
            continue
        seg_end = _segment_end(cmd, m.end())
        if GREP_ONLY_RX.search(cmd, m.end(), seg_end):
            return True
        skip = seg_end
    return False


def _awk_print(cmd: str) -> bool:
    """等價於 `awk[^\\|\\r\\n]*\\{[^\\}]*print`。

    每段只看最左的 awk;其後同段內的每個 `{`,要求「其後第一個 print」出現在
    「其後第一個 `}`」之前。失敗時直接跳到該 `}` 之後的下一個 `{`(中間的 `{` 必然同樣失敗)。

    Args:
        cmd: 整段指令。

    Returns:
        命中則為 True。
    """
    skip = 0
    for m in AWK_RX.finditer(cmd):
        if m.start() < skip:
            continue
        seg_end = _segment_end(cmd, m.end())
        skip = seg_end
        brace = cmd.find('{', m.end(), seg_end)
        print_pos = -1
        while brace != -1:
            if print_pos < brace + 1:
                pm = PRINT_RX.search(cmd, brace + 1)
                if pm is None:
                    return False  # 之後再也沒有 print,後面的 awk 也不可能命中
                print_pos = pm.start()
            close = cmd.find('}', brace + 1)
            if close == -1 or print_pos < close:
                return True
            brace = cmd.find('{', close + 1, seg_end)
    return False


def _echo_secret_var(cmd: str) -> bool:
    r"""等價於 `\b(echo|printf|Write-Host|Write-Output)\b[^\|\r\n]*` + secretVarRx。

    每段只需看最左的動詞,然後在該段剩餘範圍內找 secretVarRx。

    Args:
        cmd: 整段指令。

    Returns:
        命中則為 True。
    """
    if '$' not in cmd or SECRET_VAR_RX.search(cmd) is None:
        return False
    skip = 0
    for m in ECHO_VERB_RX.finditer(cmd):
        if m.start() < skip:
            continue
        seg_end = _segment_end(cmd, m.end())
        if SECRET_VAR_RX.search(cmd, m.end(), seg_end):
            return True
        skip = seg_end
    return False


def _revealing_shape(cmd: str) -> bool:
    """對應 .ps1 的 `$cmd -imatch $revealingCmdRx`。

    Args:
        cmd: 整段指令。

    Returns:
        指令形狀是否屬於會切出原始內容的類型。
    """
    return bool(
        CUT_RX.search(cmd)
        or HEAD_C_RX.search(cmd)
        or _grep_only(cmd)
        or SED_N_RX.search(cmd)
        or _awk_print(cmd)
        or BASE64_RX.search(cmd)
        or XXD_RX.search(cmd)
        or STRINGS_RX.search(cmd)
        or SUBSTRING_RX.search(cmd)
        or ('[' in cmd and SLICE_RX.search(cmd))
        or REPLACE_RX.search(cmd)
    )


def is_revealing_command(cmd: str) -> bool:
    """對應 .ps1 的 Test-RevealingCommand。

    Args:
        cmd: Bash 或 PowerShell 的指令文字。

    Returns:
        會把 secret 印出來則為 True。
    """
    if not cmd:
        return False
    touches_secret = bool(
        SECRET_FILE_RX.search(cmd) or ('$' in cmd and SECRET_VAR_RX.search(cmd))
    )
    if touches_secret and _revealing_shape(cmd):
        return True
    if _echo_secret_var(cmd):
        return True
    if PRINTENV_RX.search(cmd):
        return True
    if ENV_HINT_RX.search(cmd):
        if ENV_BARE_RX.search(cmd) or GCI_ENV_RX.search(cmd):
            return True
        if GETENV_HINT_RX.search(cmd) and GETENV_RX.search(cmd):
            return True
    return False


def _as_text(value: Any) -> str:
    """把 JSON 欄位轉成字串,None 視為空字串(對應 PowerShell 的 "$null" 插值)。"""
    if value is None:
        return ''
    return value if isinstance(value, str) else str(value)


def _only_match_is_true(value: Any) -> bool:
    """對應 .ps1 的 `$onlyMatch -eq $true`(含 PowerShell 的型別轉換:1、"true" 也算)。"""
    if value is True:
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1
    if isinstance(value, str):
        return value.lower() == 'true'
    return False


def _write_stderr(message: str) -> None:
    """以 UTF-8 位元組寫 stderr,不依賴主控台碼頁。"""
    sys.stderr.buffer.write((message + '\n').encode('utf-8'))
    sys.stderr.buffer.flush()


def evaluate(payload: Any) -> str | None:
    """依事件內容判斷是否擋下。

    Args:
        payload: stdin 解析出的 JSON。

    Returns:
        要寫到 stderr 的擋下訊息;放行則為 None。
    """
    if not isinstance(payload, dict):
        return None
    tool_name = payload.get('tool_name')
    if not isinstance(tool_name, str):
        return None
    tool_input = payload.get('tool_input')
    if not isinstance(tool_input, dict):
        tool_input = {}
    if TOOL_SHELL_RX.search(tool_name):
        cmd = tool_input.get('command')
        if isinstance(cmd, str) and is_revealing_command(cmd):
            return BASH_BLOCK_MSG
        return None
    if TOOL_GREP_RX.search(tool_name):
        target = _as_text(tool_input.get('path')) + ' ' + _as_text(tool_input.get('glob'))
        if SECRET_FILE_RX.search(target):
            mode = tool_input.get('output_mode')
            mode_is_content = isinstance(mode, str) and mode.lower() == 'content'
            if mode_is_content or _only_match_is_true(tool_input.get('-o')):
                return GREP_BLOCK_MSG.format(target=target)
    return None


def main() -> int:
    """hook 進入點;任何例外都放行(fail-open)。

    Returns:
        結束代碼:0 放行、2 擋下。
    """
    try:
        raw = sys.stdin.buffer.read().decode('utf-8-sig', errors='replace')
        if not raw:
            return 0
        message = evaluate(json.loads(raw))
        if message is None:
            return 0
        _write_stderr(message)
        return 2
    except Exception:  # noqa: BLE001 -- 設計規定:未預期例外一律放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
