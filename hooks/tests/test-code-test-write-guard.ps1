# test-code-test-write-guard.ps1 — feeds JSON to code_test_write_guard.py via pipe and checks $LASTEXITCODE
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\hooks\tests\test-code-test-write-guard.ps1
param([string]$GuardPath = 'C:\Users\USER\.claude\hooks\code_test_write_guard.py')
$guard = $GuardPath
$pyExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$sb = 'C:\Users\USER\AppData\Local\Temp\claude\sess\scratchpad\code-test-sandbox\task'

function ToJson([string]$key, [string]$path) {
  return (@{ tool_name = 'Write'; tool_input = @{ $key = $path } } | ConvertTo-Json -Compress)
}

function Invoke-Guard([string]$json) {
  $null = $json | & $pyExe -S -X utf8 $guard 2>$null
  return $LASTEXITCODE
}

$cases = @(
  @{ Name = 'inside sandbox';             Expect = 0; Json = (ToJson 'file_path' "$sb\a.txt") },
  @{ Name = 'outside sandbox';            Expect = 2; Json = (ToJson 'file_path' 'C:\Users\USER\Desktop\a.txt') },
  @{ Name = 'dotdot escape from sandbox'; Expect = 2; Json = (ToJson 'file_path' "$sb\..\..\..\..\..\..\evil.txt") },
  @{ Name = 'forward slashes inside';     Expect = 0; Json = (ToJson 'file_path' ("$sb\b.txt" -replace '\\', '/')) },
  @{ Name = 'forward slashes outside';    Expect = 2; Json = (ToJson 'file_path' 'C:/Users/USER/.claude/settings.json') },
  @{ Name = 'uppercase path inside';      Expect = 0; Json = (ToJson 'file_path' ("$sb\c.txt").ToUpper()) },
  @{ Name = 'duplicate keys, case only';  Expect = 2; Json = '{"tool_input":{"file_path":"C:\\Users\\USER\\AppData\\Local\\Temp\\claude\\x\\code-test-sandbox\\a","File_Path":"C:\\a"}}' },
  @{ Name = 'malformed JSON';             Expect = 2; Json = '{not valid json' },
  @{ Name = 'notebook_path inside';       Expect = 0; Json = (ToJson 'notebook_path' "$sb\n.ipynb") },
  @{ Name = 'notebook_path outside';      Expect = 2; Json = (ToJson 'notebook_path' 'C:\Users\USER\n.ipynb') },
  @{ Name = 'no path at all';             Expect = 2; Json = '{"tool_input":{}}' },
  @{ Name = 'sandbox part but wrong root'; Expect = 2; Json = (ToJson 'file_path' 'D:\x\code-test-sandbox\a.txt') }
)

$pass = 0; $fail = 0
foreach ($c in $cases) {
  $actual = Invoke-Guard $c.Json
  $ok = ($actual -eq $c.Expect)
  if ($ok) { $pass++ } else { $fail++ }
  Write-Output ("{0} | expect={1} | actual={2} | {3}" -f $c.Name, $c.Expect, $actual, $(if ($ok) { 'PASS' } else { 'FAIL' }))
}
Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $pass, $fail)
if ($fail -gt 0) { exit 1 }
exit 0
