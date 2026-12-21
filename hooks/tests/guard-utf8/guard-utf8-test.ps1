# guard-utf8-test.ps1 -- feeds hook payloads (raw UTF-8 bytes on stdin, like Claude Code does) to the three
# PreToolUse guards and checks exit codes / stderr. ASCII-only on purpose (41-lessons L110): every CJK string
# below is built from code points at runtime.
# Usage: pwsh -NoProfile -File guard-utf8-test.ps1 [-Dir <folder holding the 2 write-guard .ps1 files>] [-HarnessGuardPath <harness_guard.py>]
#   -HarnessGuardPath only drives the H-series cases; the .py guard runs under python -X utf8 (the two write-guards are .ps1 and run under pwsh).
# Exit: 0 = all cases PASS, 1 = some FAIL, 3 = precondition failed (test is not valid in this environment).
param(
  [string]$Dir = 'C:\Users\USER\.claude\hooks',
  [string]$HarnessGuardPath = 'C:\Users\USER\.claude\hooks\harness_guard.py'
)

$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
function ConvertTo-Cjk([int[]]$CodePoints) { -join ($CodePoints | ForEach-Object { [char]$_ }) }

# Real-world strings taken from 41-lessons (L54: fixtures must come from real data, not idealised samples).
$cjkDeskA = ConvertTo-Cjk 0x63A8, 0x7504, 0x516C, 0x7248                 # Desktop folder in L110/L115/L116
$cjkDeskB = ConvertTo-Cjk 0x8B80, 0x66F8, 0x8A08, 0x756B, 0x53C3, 0x8003 # its subfolder (L110 cwd)
$cjkDrive = ConvertTo-Cjk 0x96DC                                         # D:\<1 char> in L122
$cjkText  = (ConvertTo-Cjk 0x8B80, 0x66F8, 0x8A08, 0x756B, 0xFF0C, 0x63A8, 0x7504, 0x516C, 0x7248, 0x3002) # L131-style sentence, fullwidth punctuation
$cwdZhA   = "C:\Users\USER\Desktop\$cjkDeskA\$cjkDeskB"                  # L110 / L111 / L115 / L116
$cwdZhB   = "D:\$cjkDrive\sample-org-absent-copy"                       # L122
$cwdAscii = 'C:\Users\USER'
$sandbox  = 'C:\Users\USER\AppData\Local\Temp\claude\C--Users-USER-Desktop-vosk-test\run1\scratchpad\code-test-sandbox'
$zhFile   = "C:\Users\USER\Desktop\$cjkDeskA\a.txt"

$guardV = Join-Path $Dir 'verifier-write-guard.ps1'
$guardC = Join-Path $Dir 'code-test-write-guard.ps1'
$guardH = $HarnessGuardPath
$pythonExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
foreach ($g in @($guardV, $guardC, $guardH)) { if (-not (Test-Path -LiteralPath $g)) { Write-Output "PRECONDITION FAILED: missing $g"; exit 3 } }
if (Test-Path -LiteralPath 'C:\Users\USER\.claude\harness\.unlock') { Write-Output 'PRECONDITION FAILED: harness\.unlock exists; harness-guard cases need it absent.'; exit 3 }

function New-HookJson([string]$Cwd, [string]$Tool, [hashtable]$ToolInput) {
  [ordered]@{
    session_id      = '00000000-0000-4000-8000-000000000000'
    transcript_path = 'C:\Users\USER\.claude\projects\C--Users-USER-Desktop-x\00000000-0000-4000-8000-000000000000.jsonl'
    cwd             = $Cwd
    permission_mode = 'default'
    hook_event_name = 'PreToolUse'
    tool_name       = $Tool
    tool_input      = $ToolInput
  } | ConvertTo-Json -Compress -Depth 5
}

# NoWindow=$true gives the child its own hidden console (code page 950 on this machine, like the real hook runner);
# NoWindow=$false inherits the caller's console code page.
function Invoke-GuardProcess([string]$Script, [string]$Stdin, [bool]$NoWindow, [string]$Command) {
  $isPy = (-not $Command) -and $Script.EndsWith('.py', [System.StringComparison]::OrdinalIgnoreCase)
  $psi = [System.Diagnostics.ProcessStartInfo]::new($(if ($isPy) { $pythonExe } else { 'pwsh' }))
  $argv = if ($Command) { @('-NoProfile', '-Command', $Command) } elseif ($isPy) { @('-X', 'utf8', $Script) } else { @('-NoProfile', '-File', $Script) }
  foreach ($a in $argv) { $psi.ArgumentList.Add($a) }
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardError = $true
  $psi.RedirectStandardOutput = $true
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $NoWindow
  $proc = [System.Diagnostics.Process]::Start($psi)
  $bytes = $utf8.GetBytes($Stdin)
  $proc.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
  $proc.StandardInput.Close()
  $errText = $proc.StandardError.ReadToEnd()
  $null = $proc.StandardOutput.ReadToEnd()
  if (-not $proc.WaitForExit(20000)) { $proc.Kill(); return [pscustomobject]@{ Exit = -1; Err = 'TIMEOUT' } }
  [pscustomobject]@{ Exit = $proc.ExitCode; Err = $errText.Trim() }
}

# Precondition: the hidden-console child must decode stdin as cp950, otherwise the old bug cannot show up here.
$childCp = (Invoke-GuardProcess '' '' $true '[Console]::Error.Write([Console]::InputEncoding.CodePage)').Err
Write-Output "childCP(hidden console)=$childCp"
if ($childCp -ne '950') { Write-Output 'PRECONDITION FAILED: hidden-console child does not use cp950; results would not reflect the real hook runner.'; exit 3 }

$cases = @(
  # verifier-write-guard: read-only must pass, write-shaped must be blocked BY A RULE (not by a parse failure).
  @{ Id = 'V01'; G = $guardV; Json = (New-HookJson $cwdZhA 'PowerShell' @{ command = 'Write-Output hi' }); Exit = 0 }
  @{ Id = 'V02'; G = $guardV; Json = (New-HookJson $cwdZhB 'Bash' @{ command = 'ls -la' }); Exit = 0 }
  @{ Id = 'V03'; G = $guardV; Json = (New-HookJson $cwdZhA 'PowerShell' @{ command = "Get-Content -LiteralPath '$zhFile'" }); Exit = 0 }
  @{ Id = 'V04'; G = $guardV; Json = (New-HookJson $cwdAscii 'PowerShell' @{ command = "Write-Output '$cjkText'" }); Exit = 0 }
  @{ Id = 'V05'; G = $guardV; Json = (New-HookJson $cwdZhA 'PowerShell' @{ command = 'Set-Content -Path out.txt -Value hi' }); Exit = 2; Err = "rule 'powershell write cmdlet'" }
  @{ Id = 'V06'; G = $guardV; Json = (New-HookJson $cwdZhA 'Bash' @{ command = 'echo hi > out.txt' }); Exit = 2; Err = "rule 'redirection to 'out.txt''" }
  @{ Id = 'V07'; G = $guardV; Json = (New-HookJson $cwdZhB 'Bash' @{ command = 'rm -rf build' }); Exit = 2; Err = "rule 'bash write command'" }
  @{ Id = 'V08'; G = $guardV; Json = (New-HookJson $cwdZhA 'PowerShell' @{ command = "Set-Content -LiteralPath '$zhFile' -Value '$cjkText'" }); Exit = 2; Err = "rule 'powershell write cmdlet'" }
  @{ Id = 'V09'; G = $guardV; Json = (New-HookJson $cwdAscii 'PowerShell' @{ command = 'Write-Output hi' }); Exit = 0 }
  @{ Id = 'V10'; G = $guardV; Json = (New-HookJson $cwdAscii 'PowerShell' @{ command = 'Set-Content out.txt hi' }); Exit = 2; Err = "rule 'powershell write cmdlet'" }
  @{ Id = 'V11'; G = $guardV; Json = '{"cwd":"C:\\x'; Exit = 2; Err = 'could not evaluate input (fail-closed)' }
  @{ Id = 'V12'; G = $guardV; Json = ''; Exit = 2; Err = 'empty stdin (fail-closed)' }
  # code-test-write-guard: sandbox writes pass, everything else blocked with the "outside the sandbox" reason.
  @{ Id = 'C01'; G = $guardC; Json = (New-HookJson $cwdZhA 'Write' @{ file_path = "$sandbox\a.txt"; content = 'x' }); Exit = 0 }
  @{ Id = 'C02'; G = $guardC; Json = (New-HookJson $cwdZhB 'Write' @{ file_path = "$sandbox\$cjkDeskB.txt"; content = $cjkText }); Exit = 0 }
  @{ Id = 'C03'; G = $guardC; Json = (New-HookJson $cwdZhA 'Write' @{ file_path = $zhFile; content = 'x' }); Exit = 2; Err = 'is outside the sandbox' }
  @{ Id = 'C04'; G = $guardC; Json = (New-HookJson $cwdZhA 'Write' @{ file_path = "$sandbox\..\..\..\evil.txt"; content = 'x' }); Exit = 2; Err = 'is outside the sandbox' }
  @{ Id = 'C05'; G = $guardC; Json = (New-HookJson $cwdAscii 'Write' @{ file_path = "$sandbox\a.txt"; content = 'x' }); Exit = 0 }
  @{ Id = 'C06'; G = $guardC; Json = (New-HookJson $cwdAscii 'Write' @{ file_path = 'C:\Users\USER\Desktop\a.txt'; content = 'x' }); Exit = 2; Err = 'is outside the sandbox' }
  @{ Id = 'C07'; G = $guardC; Json = '{"cwd":"C:\\x'; Exit = 2; Err = 'could not evaluate input (fail-closed)' }
  @{ Id = 'C08'; G = $guardC; Json = ''; Exit = 2; Err = 'empty stdin (fail-closed)' }
  # harness-guard (.unlock absent): protected files blocked, others pass, parse errors still fail-open.
  @{ Id = 'H01'; G = $guardH; Json = (New-HookJson $cwdZhA 'Edit' @{ file_path = 'C:\Users\USER\.claude\CLAUDE.md'; old_string = 'a'; new_string = 'b' }); Exit = 2; Err = 'BLOCKED by harness-guard' }
  @{ Id = 'H02'; G = $guardH; Json = (New-HookJson $cwdZhB 'Write' @{ file_path = 'C:\Users\USER\.claude\hooks\harness_guard.py'; content = 'x' }); Exit = 2; Err = 'BLOCKED by harness-guard' }
  @{ Id = 'H03'; G = $guardH; Json = (New-HookJson $cwdZhA 'Edit' @{ file_path = 'C:\Users\USER\.claude\harness\10-dispatch.md'; old_string = $cjkText; new_string = "$cjkDeskB`n$cjkText" }); Exit = 2; Err = 'BLOCKED by harness-guard' }
  @{ Id = 'H04'; G = $guardH; Json = (New-HookJson $cwdZhA 'Edit' @{ file_path = 'C:\Users\USER\.claude\harness\41-lessons.md'; old_string = $cjkText; new_string = $cjkDeskB }); Exit = 0 }
  @{ Id = 'H05'; G = $guardH; Json = (New-HookJson $cwdZhA 'Write' @{ file_path = $zhFile; content = $cjkText }); Exit = 0 }
  @{ Id = 'H06'; G = $guardH; Json = (New-HookJson $cwdAscii 'Edit' @{ file_path = 'C:\Users\USER\.claude\CLAUDE.md'; old_string = 'a'; new_string = 'b' }); Exit = 2; Err = 'BLOCKED by harness-guard' }
  @{ Id = 'H07'; G = $guardH; Json = (New-HookJson $cwdAscii 'Edit' @{ file_path = 'C:\Users\USER\.claude\settings.json'; old_string = 'a'; new_string = 'b' }); Exit = 2; Err = 'BLOCKED by harness-guard' }
  @{ Id = 'H08'; G = $guardH; Json = '{"cwd":"C:\\x'; Exit = 0 }
  # ASCII cwd but CJK edit content: harness docs are written in Chinese, so this is the everyday edit shape.
  @{ Id = 'H09'; G = $guardH; Json = (New-HookJson $cwdAscii 'Edit' @{ file_path = 'C:\Users\USER\.claude\harness\10-dispatch.md'; old_string = "$cjkDeskB$cjkText"; new_string = "$cjkText`n$cjkDeskA\$cjkDeskB" }); Exit = 2; Err = 'BLOCKED by harness-guard' }
  @{ Id = 'V13'; G = $guardV; Json = (New-HookJson $cwdAscii 'Bash' @{ command = "grep -n '$cjkDeskB' 'C:\Users\USER\Desktop\$cjkDeskA\$cjkDeskB\a.md'" }); Exit = 0 }
)

$pass = 0; $total = 0
foreach ($mode in @(@{ Name = 'cp950'; NoWindow = $true }, @{ Name = 'inherit'; NoWindow = $false })) {
  foreach ($c in $cases) {
    $total++
    $isZh = $c.Json.ToCharArray() | Where-Object { [int]$_ -gt 127 } | Select-Object -First 1
    if (($c.Id -notin @('V09', 'V10', 'V11', 'V12', 'C05', 'C06', 'C07', 'C08', 'H06', 'H07', 'H08')) -and -not $isZh) {
      Write-Output "INVALID $($c.Id) [$($mode.Name)] payload has no raw non-ASCII char (ConvertTo-Json escaped it?)"; continue
    }
    $r = Invoke-GuardProcess $c.G $c.Json $mode.NoWindow
    $ok = ($r.Exit -eq $c.Exit) -and ((-not $c.Err) -or $r.Err.Contains($c.Err))
    if ($ok) { $pass++ }
    $tag = if ($ok) { 'PASS' } else { 'FAIL' }
    $errShort = if ($r.Err.Length -gt 110) { $r.Err.Substring(0, 110) + '...' } else { $r.Err }
    Write-Output ("{0} {1} [{2}] {3} expect={4} got={5} stderr={6}" -f $tag, $c.Id, $mode.Name, (Split-Path -Leaf $c.G), $c.Exit, $r.Exit, $errShort)
  }
}
Write-Output "RESULT: $pass/$total PASS (dir=$Dir)"
if ($pass -eq $total) { exit 0 } else { exit 1 }
