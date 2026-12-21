# verifier-write-guard.ps1 — PreToolUse hook (Bash|PowerShell), attached via agents\verifier.md frontmatter
# Blocks write-shaped shell commands while the verifier agent runs (verifier is read-only; its Bash/PowerShell is for running checks only).
# Spec: C:\Users\USER\Desktop\Qualiow借鏡-修改提案.md appendix P11-b. Origin: 41-lessons L101.
# Order matters:
#   (1) language write APIs are matched on the FULL command, because that code usually sits inside quotes or a
#       heredoc body (python -c "open('f','w')", python - <<'EOF' ...);
#   (2) heredoc bodies and quoted strings are then stripped, so '>' and command words that are only data
#       (grep "a>b", print(1 > 0)) are not mistaken for redirection, bash write commands or PowerShell write cmdlets.
# Fail-closed by design: empty stdin, JSON parse error or missing command => exit 2 (hook only runs while verifier is active).
# Mechanism-level backup for the written ban; like secret-guard it cannot stop deliberately obfuscated writes.
# stderr is English on purpose (avoids the Big5 stderr mojibake seen with claim-guard).
$ignoreCase = [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
$ignoreCaseMultiline = $ignoreCase -bor [System.Text.RegularExpressions.RegexOptions]::Multiline
# Start of a command segment (line start, ; & | ( backtick, newline or $( ), optionally prefixed by sudo.
$cmdStart = '(?:^|[;&|(`\n]|\$\()[ \t]*(?:sudo[ \t]+)?'

# Rules checked on the full command (language-level write APIs).
$apiRules = @(
  @{ Name = 'python open() write mode'; Pattern = '\bopen\((?:[^()\n]|\([^()\n]*\))*?,\s*(?:mode\s*=\s*)?[\x27\x22][wax][bt+]*[\x27\x22]' },
  @{ Name = 'python write_text/write_bytes'; Pattern = '\.write_(?:text|bytes)\(' },
  @{ Name = 'python shutil copy/move/rmtree'; Pattern = '\bshutil\.(?:copy\w*|move|rmtree)\(' },
  @{ Name = 'python os remove/rename/mkdir'; Pattern = '\bos\.(?:remove|unlink|rename|mkdir|makedirs)\(' },
  @{ Name = 'node fs write/delete/copy'; Pattern = '\bfs\.(?:promises\.)?(?:write\w*|append\w*|unlink\w*|rm\w*|mkdir\w*|copy\w*|rename\w*)\(' }
)

# Rules checked after heredoc bodies and quoted strings are removed.
$shellRules = @(
  @{ Name = 'bash write command'; Pattern = $cmdStart + '(?:tee|cp|mv|rm|mkdir|touch|dd|ln|install|truncate|chmod|chown)(?=[ \t]|$)' },
  @{ Name = 'sed in-place'; Pattern = '\bsed\b[^|;&\n]*?[ \t](?:-[A-Za-z]*i[A-Za-z]*|--in-place\S*)(?=[ \t]|$)' },
  @{ Name = 'git mutating subcommand'; Pattern = $cmdStart + 'git[ \t]+(?:-C[ \t]+\S+[ \t]+)?(?:add|commit|checkout|reset|restore|stash|clean|apply|merge|rebase|push|mv|rm)(?=[ \t]|$)' },
  @{ Name = 'powershell write cmdlet'; Pattern = '\b(?:Set-Content|Add-Content|Out-File|New-Item|Remove-Item|Copy-Item|Move-Item|Rename-Item|Clear-Content|Tee-Object|Export-\w+)\b' },
  @{ Name = '.NET File write'; Pattern = '\[(?:System\.)?IO\.File\]::(?:Write\w*|Append\w*|Create\w*|Delete|Copy|Move)' }
)

function Block([string]$reason) {
  [Console]::Error.WriteLine("BLOCKED by verifier-write-guard: $reason")
  exit 2
}

function BlockRule([string]$rule) {
  Block "rule '$rule' matched; verifier is read-only (no file writes, deletes, moves or repo mutations)."
}

try {
  # Read stdin as UTF-8 explicitly: [Console]::In uses the console code page (cp950 here) and mangles CJK payloads (41-lessons L110/L111).
  $reader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)
  $raw = $reader.ReadToEnd()
  if (-not $raw) { Block 'empty stdin (fail-closed).' }
  $payload = $raw | ConvertFrom-Json -ErrorAction Stop
  $cmd = $payload.tool_input.command
  if (($cmd -isnot [string]) -or [string]::IsNullOrWhiteSpace($cmd)) { Block 'no command in tool_input (fail-closed).' }

  foreach ($rule in $apiRules) {
    if ([regex]::IsMatch($cmd, $rule.Pattern, $ignoreCase)) { BlockRule $rule.Name }
  }

  # Strip heredoc bodies (keep the rest of the opener line), PowerShell here-strings, then quoted strings in one left-to-right pass.
  $stripped = $cmd -replace "`r", ''
  $stripped = [regex]::Replace($stripped, '(?ms)(?<!<)<<-?[ \t]*([\x27\x22]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2[ \t]*$', '<<HD$3')
  $stripped = [regex]::Replace($stripped, '(?s)@([\x27\x22]).*?\1@', 'STR')
  $stripped = [regex]::Replace($stripped, '\x27[^\x27]*\x27|\x22(?:[^\x22\\]|\\.)*\x22', 'STR')

  # Redirection: allow only /dev/null, $null, &1, &2 as target.
  foreach ($redirect in [regex]::Matches($stripped, '>>?[ \t]*(&\d|[^\s;|&<>()]*)')) {
    $target = $redirect.Groups[1].Value
    if ($target -notin @('/dev/null', '$null', '&1', '&2')) { BlockRule "redirection to '$target'" }
  }

  foreach ($rule in $shellRules) {
    if ([regex]::IsMatch($stripped, $rule.Pattern, $ignoreCaseMultiline)) { BlockRule $rule.Name }
  }
  exit 0
} catch {
  Block "could not evaluate input (fail-closed): $($_.Exception.Message)"
}
