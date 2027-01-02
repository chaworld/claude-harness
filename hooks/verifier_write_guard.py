r"""verifier_write_guard.py -- PreToolUse hook (Bash|PowerShell).

Attached via agents\verifier.md frontmatter.
Blocks write-shaped shell commands while the verifier agent runs (verifier is read-only; its
Bash/PowerShell is for running checks only). Origin: 41-lessons L101. Port of
verifier-write-guard.ps1 (same rules, same messages); pwsh start-up alone cost several times more
than the check itself.

Order matters:
  (1) language write APIs are matched on the FULL command, because that code usually sits inside
      quotes or a heredoc body (python -c "open('f','w')", python - <<'EOF' ...);
  (2) heredoc bodies and quoted strings are then stripped, so '>' and command words that are only
      data (grep "a>b", print(1 > 0)) are not mistaken for redirection or write commands.
Fail-closed by design: empty stdin, JSON parse error, missing command or ANY exception (imports
included) => exit 2. Mechanism-level backup for the written ban; like secret-guard it cannot stop
deliberately obfuscated writes.
stderr is English on purpose.
"""
import sys


def block(reason: str) -> int:
    """Write the reason to stderr and return the blocking exit code."""
    text = 'BLOCKED by verifier-write-guard: ' + reason + '\n'
    sys.stderr.buffer.write(text.encode('utf-8', 'replace'))
    sys.stderr.buffer.flush()
    return 2


def block_rule(rule: str) -> int:
    """Block because a named rule matched."""
    return block(f"rule '{rule}' matched; verifier is read-only "
                 "(no file writes, deletes, moves or repo mutations).")


# Start of a command segment: line start, ; & | ( backtick, newline or $( ), optional sudo.
CMD_START = r'(?:^|[;&|(`\n]|\$\()[ \t]*(?:sudo[ \t]+)?'

# Rules checked on the full command (language-level write APIs).
API_RULES = (
    ('python open() write mode',
     r'\bopen\((?:[^()\n]|\([^()\n]*\))*?,\s*(?:mode\s*=\s*)?[\x27\x22][wax][bt+]*[\x27\x22]'),
    ('python write_text/write_bytes', r'\.write_(?:text|bytes)\('),
    ('python shutil copy/move/rmtree', r'\bshutil\.(?:copy\w*|move|rmtree)\('),
    ('python os remove/rename/mkdir', r'\bos\.(?:remove|unlink|rename|mkdir|makedirs)\('),
    ('node fs write/delete/copy',
     r'\bfs\.(?:promises\.)?(?:write\w*|append\w*|unlink\w*|rm\w*|mkdir\w*|copy\w*|rename\w*)\('),
)

# Rules checked after heredoc bodies and quoted strings are removed.
SHELL_RULES = (
    ('bash write command',
     CMD_START + r'(?:tee|cp|mv|rm|mkdir|touch|dd|ln|install|truncate|chmod|chown)(?=[ \t]|$)'),
    ('sed in-place', r'\bsed\b[^|;&\n]*?[ \t](?:-[A-Za-z]*i[A-Za-z]*|--in-place\S*)(?=[ \t]|$)'),
    ('git mutating subcommand',
     CMD_START + r'git[ \t]+(?:-C[ \t]+\S+[ \t]+)?'
     r'(?:add|commit|checkout|reset|restore|stash|clean|apply|merge|rebase|push|mv|rm)(?=[ \t]|$)'),
    ('powershell write cmdlet',
     r'\b(?:Set-Content|Add-Content|Out-File|New-Item|Remove-Item|Copy-Item|Move-Item|Rename-Item'
     r'|Clear-Content|Tee-Object|Export-\w+)\b'),
    ('.NET File write',
     r'\[(?:System\.)?IO\.File\]::(?:Write\w*|Append\w*|Create\w*|Delete|Copy|Move)'),
)

HEREDOC_BODY = r'(?ms)(?<!<)<<-?[ \t]*([\x27\x22]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2[ \t]*$'
HERE_STRING = r'(?s)@([\x27\x22]).*?\1@'
QUOTED = r'\x27[^\x27]*\x27|\x22(?:[^\x22\\]|\\.)*\x22'
REDIRECT = r'>>?[ \t]*(&\d|[^\s;|&<>()]*)'
ALLOWED_TARGETS = ('/dev/null', '$null', '&1', '&2')


def check(cmd: str) -> int:
    """Return 0 when the command looks read-only, 2 (reason on stderr) when it is write-shaped."""
    import re
    for name, pattern in API_RULES:
        if re.search(pattern, cmd, re.IGNORECASE):
            return block_rule(name)

    stripped = cmd.replace('\r', '')
    stripped = re.sub(HEREDOC_BODY, r'<<HD\3', stripped)
    stripped = re.sub(HERE_STRING, 'STR', stripped)
    stripped = re.sub(QUOTED, 'STR', stripped)

    # Redirection: allow only /dev/null, $null, &1, &2 as target.
    for target in re.findall(REDIRECT, stripped):
        if target.lower() not in ALLOWED_TARGETS:
            return block_rule(f"redirection to '{target}'")

    for name, pattern in SHELL_RULES:
        if re.search(pattern, stripped, re.IGNORECASE | re.MULTILINE):
            return block_rule(name)
    return 0


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    """Reject keys that differ only by case, as ConvertFrom-Json does (raises => fail-closed)."""
    if len({key.lower() for key, _ in pairs}) != len(pairs):
        raise ValueError('duplicate keys (case-insensitive) in JSON input')
    return dict(pairs)


def main() -> int:
    """Hook entry point; every failure path blocks."""
    raw = sys.stdin.buffer.read().decode('utf-8-sig', 'replace')
    if not raw:
        return block('empty stdin (fail-closed).')
    import json
    payload = json.loads(raw, object_pairs_hook=unique_keys)
    tool_input = payload.get('tool_input') if isinstance(payload, dict) else None
    cmd = tool_input.get('command') if isinstance(tool_input, dict) else None
    if not isinstance(cmd, str) or not cmd.strip():
        return block('no command in tool_input (fail-closed).')
    return check(cmd)


if __name__ == '__main__':
    try:
        CODE = main()
    except BaseException as exc:  # noqa: BLE001 -- fail-closed: exit 1 would allow the command
        CODE = block(f'could not evaluate input (fail-closed): {exc}')
    sys.exit(CODE)
