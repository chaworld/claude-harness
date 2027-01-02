r"""code_test_write_guard.py -- PreToolUse hook (Write|Edit|NotebookEdit).

Attached via agents\code-test.md frontmatter.

Allows writes only inside the code-test sandbox (case-insensitive, both parts required):
  C:\Users\USER\AppData\Local\Temp\claude\...\code-test-sandbox\...
Anything else => exit 2 (blocked). Port of code-test-write-guard.ps1 (same rules, same messages).
Fail-closed by design (opposite of harness_guard.py): empty stdin, JSON parse error, missing path
or ANY exception => exit 2. Reason: this hook only runs while code-test is active and is its only
hard fence; a false block is cheaper than a leak. stderr is English on purpose.
"""
import sys

ALLOWED_ROOT = 'C:\\Users\\USER\\AppData\\Local\\Temp\\claude\\'
SANDBOX_PART = '\\code-test-sandbox\\'
ROOT_HINT = f'Allowed root: {ALLOWED_ROOT} (path must contain {SANDBOX_PART})'


def block(reason: str) -> int:
    """Write the reason to stderr and return the blocking exit code."""
    text = 'BLOCKED by code-test-write-guard: ' + reason + '\n'
    sys.stderr.buffer.write(text.encode('utf-8', 'replace'))
    sys.stderr.buffer.flush()
    return 2


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    """Reject keys that differ only by case, as ConvertFrom-Json does (raises => fail-closed)."""
    if len({key.lower() for key, _ in pairs}) != len(pairs):
        raise ValueError('duplicate keys (case-insensitive) in JSON input')
    return dict(pairs)


def main() -> int:
    """Hook entry point; every failure path blocks."""
    raw = sys.stdin.buffer.read().decode('utf-8-sig', 'replace')
    if not raw:
        return block('empty stdin (fail-closed). ' + ROOT_HINT)
    import json
    import os
    payload = json.loads(raw, object_pairs_hook=unique_keys)
    tool_input = payload.get('tool_input') if isinstance(payload, dict) else None
    if not isinstance(tool_input, dict):
        tool_input = {}
    target = tool_input.get('file_path') or tool_input.get('notebook_path')
    if not target:
        return block('no file_path/notebook_path in tool_input (fail-closed). ' + ROOT_HINT)
    if not isinstance(target, str) or '\0' in target:
        return block('could not evaluate input (fail-closed): path is not a plain string')

    # Normalize separators and resolve '..' first, so 'sandbox\..\..\x' cannot escape the checks.
    full = os.path.abspath(target.replace('/', '\\'))
    low = full.lower()
    if low.startswith(ALLOWED_ROOT.lower()) and SANDBOX_PART in low:
        return 0
    return block(f"'{full}' is outside the sandbox. Allowed root: {ALLOWED_ROOT} "
                 f'(path must also contain {SANDBOX_PART})')


if __name__ == '__main__':
    try:
        CODE = main()
    except BaseException as exc:  # noqa: BLE001 -- fail-closed: exit 1 would let the write through
        CODE = block(f'could not evaluate input (fail-closed): {exc}')
    sys.exit(CODE)
