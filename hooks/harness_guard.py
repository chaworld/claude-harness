"""harness_guard.py -- PreToolUse hook (Edit|Write|NotebookEdit)。

擋下對受保護 harness 檔案的寫入,除非 C:\\Users\\USER\\.claude\\harness\\.unlock 存在
(.unlock 只能由使用者建立;分級規則見 harness\\40-evolution.md)。
失敗模式:空 stdin、壞 JSON、未預期例外一律放行(exit 0),絕不讓一般編輯壞掉。
設計:docs\\designs\\2026-12-02-hook-python-改寫.md。只用標準庫。

用法:
    harness_guard.py                  從 stdin 讀事件 JSON,命中保護清單 exit 2。
    harness_guard.py --dump-protected 印出 PROTECTED 的 JSON 陣列後 exit 0(供測試取清單)。
"""
import json
import os
import re
import sys

UNLOCK_PATH: str = r'C:\Users\USER\.claude\harness\.unlock'

# 受保護檔的路徑正規表示式(比對時不分大小寫);新增條目寫法比照 agentlog.py 那條。
PROTECTED: tuple[str, ...] = (
    r'\\\.claude\\CLAUDE\.md$',
    r'\\\.claude\\settings\.json$',
    r'\\harness\\00-diagnosis\.md$',
    r'\\harness\\10-dispatch\.md$',
    r'\\harness\\20-judgment\.md$',
    r'\\harness\\30-templates\.md$',
    r'\\harness\\40-evolution\.md$',
    r'\\harness\\90-handover\.md$',
    r'\\\.claude\\skills\\web-research\\',
    r'\\\.claude\\agents\\scout\.md$',
    r'\\\.claude\\agents\\verifier\.md$',
    r'\\\.claude\\agents\\code-test\.md$',
    r'\\\.claude\\hooks\\code-test-write-guard\.ps1$',
    r'\\\.claude\\hooks\\verifier-write-guard\.ps1$',
    r'\\\.claude\\hooks\\lessons-id-hook\.ps1$',
    r'\\\.claude\\scripts\\check-lessons-ids\.ps1$',
    r'\\\.claude\\hooks\\claim-guard\.ps1$',
    r'\\\.claude\\hooks\\claim-guard\.json$',
    r'\\\.claude\\hooks\\notify-phone\.ps1$',
    r'\\\.claude\\hooks\\agentlog\\agentlog\.py$',
    r'\\\.claude\\hooks\\agentlog\\agentlog\.json$',
    r'\\\.claude\\hooks\\memory\\memory_common\.py$',
    r'\\\.claude\\hooks\\memory\\memory_index\.py$',
    r'\\\.claude\\hooks\\memory\\recall_hook\.py$',
    r'\\\.claude\\hooks\\memory\\read_hook\.py$',
    r'\\\.claude\\hooks\\memory\\progress_hook\.py$',
    r'\\\.claude\\hooks\\bgtask\\stdin_guard\.py$',
    r'\\\.claude\\hooks\\bgtask\\bg_watch\.py$',
    r'\\\.claude\\statusline\.py$',
    r'\\\.claude\\hooks\\harness_guard\.py$',
    r'\\\.claude\\hooks\\secret_guard\.py$',
    r'\\\.claude\\hooks\\agent_model_guard\.py$',
    r'\\\.claude\\hooks\\char_integrity_hook\.py$',
    r'\\\.claude\\hooks\\repeat_mistake_hook\.py$',
    r'\\\.claude\\hooks\\lessons_inject_hook\.py$',
    r'\\\.claude\\hooks\\leftover_process_hook\.py$',
    r'\\\.claude\\hooks\\hook-health-check\.ps1$',
    r'\\\.claude\\hooks\\done_gate\.py$',
    r'\\\.claude\\hooks\\done_gate\.json$',
    r'\\\.claude\\hooks\\pitfall_guard\.py$',
)

_COMPILED: tuple[re.Pattern[str], ...] = tuple(re.compile(rx, re.IGNORECASE) for rx in PROTECTED)

_BLOCK_TEMPLATE: str = (
    "BLOCKED by harness-guard: '{path}' is a protected harness file (red/yellow tier, see "
    r"C:\Users\USER\.claude\harness\40-evolution.md). If the USER already approved this exact "
    r"change, ask the USER to run:  New-Item C:\Users\USER\.claude\harness\.unlock  - then retry, "
    "and delete .unlock right after."
)


def extract_path(payload: object) -> str:
    """從事件 JSON 取出目標路徑(file_path,沒有則 notebook_path)。

    Args:
        payload: json.loads 的結果。

    Returns:
        路徑字串;取不到(含型別不符)時回空字串。
    """
    if not isinstance(payload, dict):
        return ''
    tool_input = payload.get('tool_input')
    if not isinstance(tool_input, dict):
        return ''
    path = tool_input.get('file_path') or tool_input.get('notebook_path')
    return path if isinstance(path, str) else ''


def find_match(path: str) -> bool:
    """路徑(正斜線先轉反斜線)是否命中任一保護樣式。

    Args:
        path: 目標檔案路徑。

    Returns:
        命中回 True。
    """
    normalized = path.replace('/', '\\')
    return any(rx.search(normalized) for rx in _COMPILED)


def main() -> int:
    """入口。

    Returns:
        結束代碼:0 放行(含任何失敗)、2 擋下。
    """
    try:
        if '--dump-protected' in sys.argv[1:]:
            sys.stdout.write(json.dumps(list(PROTECTED)) + '\n')
            return 0
        raw = sys.stdin.buffer.read().decode('utf-8-sig', errors='replace')
        if not raw.strip():
            return 0
        path = extract_path(json.loads(raw))
        if not path:
            return 0
        if os.path.exists(UNLOCK_PATH):
            return 0
        if find_match(path):
            message = _BLOCK_TEMPLATE.format(path=path.replace('/', '\\')) + '\n'
            sys.stderr.buffer.write(message.encode('utf-8'))
            sys.stderr.buffer.flush()
            return 2
        return 0
    except Exception:  # noqa: BLE001 -- 設計規定:任何未預期例外都放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
