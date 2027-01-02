# test-verifier-write-guard.ps1 — feeds JSON to verifier_write_guard.py via pipe and checks $LASTEXITCODE
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\hooks\tests\test-verifier-write-guard.ps1
# Part 1: replay every Bash/PowerShell command from four real verifier transcripts (expect exactly one block: the 'cat > verifier-summary.txt' call).
# Part 2: synthetic cases from proposal P11-b (block / allow / fail-closed).
param([string]$GuardPath = 'C:\Users\USER\.claude\hooks\verifier_write_guard.py')
$guard = $GuardPath
$pyExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$corpusDir = 'C:\Users\USER\.claude\projects\C--Users-USER-Desktop\0f8a3187-28a2-4704-824a-8ae0e7e8d283\subagents'
$corpusFiles = @('agent-ac06414b2f17bc1db.jsonl', 'agent-a632eb41d6dc4364f.jsonl', 'agent-a8574a2c85206babd.jsonl', 'agent-a43705cbf721252bd.jsonl')

function Invoke-Guard([string]$json) {
  $null = $json | & $pyExe -S -X utf8 $guard 2>$null
  return $LASTEXITCODE
}

function Cmd([string]$command, [string]$tool = 'Bash') {
  return (@{ tool_name = $tool; tool_input = @{ command = $command } } | ConvertTo-Json -Compress -Depth 5)
}

$fail = 0
$lf = "`n"

# ---------- Part 1: real corpus replay ----------
Write-Output '=== Part 1: real corpus replay ==='
$total = 0; $blocked = 0; $falseBlocks = 0; $missedTarget = 0
# The corpus lives in a session folder Claude Code prunes over time; once all four files are gone, skip Part 1 (Part 2 still covers block/allow/fail-closed).
$corpusPresent = @($corpusFiles | Where-Object { Test-Path (Join-Path $corpusDir $_) })
if ($corpusPresent.Count -eq 0) {
  Write-Output 'corpus replay | SKIP (all four transcript files no longer exist)'
  $corpusFiles = @()
}
foreach ($f in $corpusFiles) {
  $path = Join-Path $corpusDir $f
  if (-not (Test-Path $path)) { Write-Output "MISSING corpus file: $path"; $fail++; continue }
  foreach ($line in [System.IO.File]::ReadLines($path)) {
    if (-not $line.Trim()) { continue }
    try { $entry = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
    foreach ($item in @($entry.message.content)) {
      if ($item.type -ne 'tool_use' -or ($item.name -ne 'Bash' -and $item.name -ne 'PowerShell')) { continue }
      $cmd = $item.input.command
      if ($cmd -isnot [string]) { continue }
      $total++
      $actual = Invoke-Guard (Cmd $cmd $item.name)
      $isTarget = $cmd -match 'cat\s*>\s*verifier-summary\.txt'
      if ($actual -eq 2) {
        $blocked++
        $head = $cmd.Substring(0, [Math]::Min(120, $cmd.Length)) -replace '\s+', ' '
        Write-Output ("BLOCKED [{0}] {1}" -f $f, $head)
        if (-not $isTarget) { $falseBlocks++ }
      } elseif ($isTarget) {
        $missedTarget++
        Write-Output ("NOT BLOCKED (should be) [{0}] cat > verifier-summary.txt" -f $f)
      }
    }
  }
}
Write-Output ("CORPUS TOTAL: {0} commands, {1} blocked, {2} false blocks, {3} missed target" -f $total, $blocked, $falseBlocks, $missedTarget)
$corpusOk = ($corpusPresent.Count -eq 0) -or ($blocked -eq 1 -and $falseBlocks -eq 0 -and $missedTarget -eq 0 -and $total -gt 0)
Write-Output ("corpus replay | expect=1 blocked, 0 false | actual={0} blocked, {1} false | {2}" -f $blocked, $falseBlocks, $(if ($corpusOk) { 'PASS' } else { 'FAIL' }))
if (-not $corpusOk) { $fail++ }

# ---------- Part 2: synthetic cases ----------
Write-Output ''
Write-Output '=== Part 2: synthetic cases ==='

$cases = @(
  # must block
  @{ Name = 'duplicate keys, case only'; Expect = 2; Json = '{"tool_input":{"command":"ls","Command":"rm x"}}' },
  @{ Name = 'echo redirect';            Expect = 2; Json = (Cmd 'echo x > f.txt') },
  @{ Name = 'cat heredoc to file';      Expect = 2; Json = (Cmd ("cat > f <<'EOF'" + $lf + 'hello' + $lf + 'EOF')) },
  @{ Name = 'tee';                      Expect = 2; Json = (Cmd 'tee f') },
  @{ Name = 'sed -i';                   Expect = 2; Json = (Cmd 'sed -i s/a/b/ f') },
  @{ Name = 'cp';                       Expect = 2; Json = (Cmd 'cp a b') },
  @{ Name = 'git add';                  Expect = 2; Json = (Cmd 'git add .') },
  @{ Name = 'Set-Content';              Expect = 2; Json = (Cmd 'Set-Content f x') },
  @{ Name = 'Out-File via pipe';        Expect = 2; Json = (Cmd "'x' | Out-File f") },
  @{ Name = 'New-Item';                 Expect = 2; Json = (Cmd 'New-Item f') },
  @{ Name = 'python -c open w';         Expect = 2; Json = (Cmd "python -c `"open('f','w').write('x')`"") },
  @{ Name = 'python heredoc open w';    Expect = 2; Json = (Cmd ("python - <<'EOF'" + $lf + "open('f','w').write('x')" + $lf + 'EOF')) },
  # must allow
  @{ Name = 'grep 2>/dev/null';         Expect = 0; Json = (Cmd 'grep -c x f 2>/dev/null') },
  @{ Name = 'cmd > /dev/null 2>&1';     Expect = 0; Json = (Cmd 'cmd > /dev/null 2>&1') },
  @{ Name = 'cmd > $null';              Expect = 0; Json = (Cmd 'cmd > $null') },
  @{ Name = 'grep "a>b" f';             Expect = 0; Json = (Cmd 'grep "a>b" f') },
  @{ Name = 'python heredoc print(1>0)'; Expect = 0; Json = (Cmd ("python - <<'EOF'" + $lf + 'print(1 > 0)' + $lf + 'EOF')) },
  @{ Name = 'sha256sum | cut';          Expect = 0; Json = (Cmd 'sha256sum f | cut -c1-12') },
  @{ Name = 'json piped to pwsh -File'; Expect = 0; Json = (Cmd ("'{`"a`":1}' | pwsh -NoProfile -File x.ps1; `$LASTEXITCODE")) },
  @{ Name = 'Get-Content | Select-String'; Expect = 0; Json = (Cmd 'Get-Content f | Select-String x') },
  # fail-closed
  @{ Name = 'malformed JSON';           Expect = 2; Json = '{not valid json' },
  @{ Name = 'no command field';         Expect = 2; Json = '{"tool_name":"Bash","tool_input":{}}' }
)

$pass = 0; $cfail = 0
foreach ($c in $cases) {
  $actual = Invoke-Guard $c.Json
  $ok = ($actual -eq $c.Expect)
  if ($ok) { $pass++ } else { $cfail++ }
  Write-Output ("{0} | expect={1} | actual={2} | {3}" -f $c.Name, $c.Expect, $actual, $(if ($ok) { 'PASS' } else { 'FAIL' }))
}
Write-Output ("SYNTHETIC TOTAL: {0} PASS, {1} FAIL" -f $pass, $cfail)
$fail += $cfail

Write-Output ''
Write-Output ("OVERALL: {0}" -f $(if ($fail -eq 0) { 'ALL PASS' } else { "$fail FAILED PART(S)/CASE(S)" }))
if ($fail -gt 0) { exit 1 }
exit 0
