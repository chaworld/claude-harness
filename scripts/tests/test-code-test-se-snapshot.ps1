#Requires -Version 7
# test-code-test-se-snapshot.ps1 — 對 code-test-se-snapshot.ps1 做前後快照比對的實測
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\scripts\tests\test-code-test-se-snapshot.ps1
# 會在 127.0.0.1 隨機埠開一個本機監聽,測完關閉;所有暫存都在 [IO.Path]::GetTempPath() 底下的一個專屬資料夾,結束時刪除。不對外連線。
$snapScript = 'C:\Users\USER\.claude\scripts\code-test-se-snapshot.ps1'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }

$work = Join-Path ([IO.Path]::GetTempPath()) ('se-snap-test-' + [guid]::NewGuid().ToString('N'))
$dirs = @{
  Temp    = Join-Path $work 'tempRoot'
  Extra   = Join-Path $work 'extra'
  Sandbox = Join-Path $work 'sandbox'
  Project = Join-Path $work 'project'
  Snap    = Join-Path $work 'snaps'
}
foreach ($d in $dirs.Values) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
New-Item -ItemType Directory -Path (Join-Path $dirs.Extra 'preexisting') -Force | Out-Null

$script:pass = 0
$script:fail = 0
$script:listener = $null
$script:spawned = $null
$script:substLetter = $null
$script:lastPort = 0

function Invoke-Snap([string]$OutFile, [string[]]$Extra = @()) {
  $argList = @('-NoProfile', '-File', $snapScript, '-Sandbox', $dirs.Sandbox, '-Project', $dirs.Project, '-Out', $OutFile, '-TempRoot', $dirs.Temp)
  if ($Extra.Count -gt 0) { $argList += @('-ExtraDirs', ($Extra -join ',')) }
  $null = & pwsh @argList 2>&1
  return $LASTEXITCODE
}

function Invoke-Compare([string]$FileA, [string]$FileB) {
  $text = (& pwsh -NoProfile -File $snapScript -Compare $FileA $FileB 2>&1 | ForEach-Object { "$_" }) -join "`n"
  return [pscustomobject]@{ Code = $LASTEXITCODE; Text = $text; Lines = @($text -split "`n") }
}

function New-SeCheck([string]$Name, [bool]$Ok, [string]$Detail) {
  return [pscustomobject]@{ Name = $Name; Ok = $Ok; Detail = $Detail }
}

function Write-Check($Check) {
  if ($Check.Ok) { $script:pass++ } else { $script:fail++ }
  $verdict = if ($Check.Ok) { 'PASS' } elseif ($Check.Detail) { "FAIL | $($Check.Detail)" } else { 'FAIL' }
  Write-Output "$($Check.Name) | $verdict"
}

# 其他程式可能在兩次快照之間開關監聽埠;每個場景最多跑 3 次,取第一次全部斷言都成立的那次(都不成立就報最後一次)。
function Invoke-Scenario([scriptblock]$Body) {
  $checks = @()
  $allOk = $false
  $tries = 0
  while ($tries -lt 3 -and -not $allOk) {
    $tries++
    $checks = @(& $Body | Where-Object { $_ -is [pscustomobject] -and $null -ne $_.PSObject.Properties['Ok'] })
    $allOk = (@($checks | Where-Object { -not $_.Ok }).Count -eq 0)
  }
  foreach ($check in $checks) { Write-Check $check }
  if ($tries -gt 1 -and $allOk) { Write-Output ("  (上面的場景第 {0} 次嘗試才成立)" -f $tries) }
}

# 工作目錄底下每個檔案的「路徑|大小|修改時間」;只看檔案,NTFS 目錄的修改時間會延後更新。
function Get-WorkFileList {
  return (Get-ChildItem -LiteralPath $work -Recurse -Force -File | ForEach-Object { "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)" } | Sort-Object) -join "`n"
}

function Stop-TestListener {
  if ($script:listener) { try { $script:listener.Stop() } catch { } ; $script:listener = $null }
}

try {
  # 0. 對照組:什麼都沒動,前後兩張快照比對 → 差異 0、exit 0
  Invoke-Scenario {
    $a = Join-Path $dirs.Snap 'c0_a.json'; $b = Join-Path $dirs.Snap 'c0_b.json'
    $null = Invoke-Snap $a; $null = Invoke-Snap $b
    $r = Invoke-Compare $a $b
    New-SeCheck '0 無變動 → 差異筆數 0、exit 0' ($r.Code -eq 0 -and $r.Lines[0] -eq '差異筆數: 0') "code=$($r.Code) out=$($r.Text)"
  }

  # a/b. 監聽埠:開之前 → 開之後(差異 1、exit 1)→ 關掉後再快照,和開之前比(差異 0、exit 0)
  Invoke-Scenario {
    Stop-TestListener
    $before = Join-Path $dirs.Snap 'cab_before.json'; $open = Join-Path $dirs.Snap 'cab_open.json'; $closed = Join-Path $dirs.Snap 'cab_closed.json'
    try {
      $null = Invoke-Snap $before
      $script:listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
      $script:listener.Start()
      $port = ([System.Net.IPEndPoint]$script:listener.LocalEndpoint).Port
      $script:lastPort = $port
      $null = Invoke-Snap $open
      $r1 = Invoke-Compare $before $open
      $openJson = Get-Content -LiteralPath $open -Raw -Encoding UTF8 | ConvertFrom-Json
      $beforeJson = Get-Content -LiteralPath $before -Raw -Encoding UTF8 | ConvertFrom-Json
      $inOpen = @($openJson.listeners | Where-Object { $_.port -eq $port }).Count
      $inBefore = @($beforeJson.listeners | Where-Object { $_.port -eq $port }).Count
      Stop-TestListener
      $null = Invoke-Snap $closed
      $r2 = Invoke-Compare $before $closed
    } finally {
      Stop-TestListener
    }
    $okLine = ($r1.Lines.Count -ge 2 -and $r1.Lines[1].StartsWith("+ 監聽埠: $port "))
    New-SeCheck 'a 開監聽埠 → 差異筆數 1、exit 1(+ 監聽埠 那一行;JSON 內該埠 開前 0 筆、開後 1 筆)' ($r1.Code -eq 1 -and $r1.Lines[0] -eq '差異筆數: 1' -and $okLine -and $inBefore -eq 0 -and $inOpen -eq 1) "code=$($r1.Code) inBefore=$inBefore inOpen=$inOpen port=$port out=$($r1.Text)"
    New-SeCheck 'b 關掉監聽埠後再快照,和開之前比 → 差異筆數 0、exit 0' ($r2.Code -eq 0 -and $r2.Lines[0] -eq '差異筆數: 0') "code=$($r2.Code) out=$($r2.Text)"
  }

  # c. TempRoot 底下新建資料夾 → 差異 1
  Invoke-Scenario {
    $before = Join-Path $dirs.Snap 'cc_before.json'; $after = Join-Path $dirs.Snap 'cc_after.json'
    $null = Invoke-Snap $before
    $made = Join-Path $dirs.Temp 'leftover_by_probe'
    New-Item -ItemType Directory -Path $made -Force | Out-Null
    try {
      $null = Invoke-Snap $after
      $r = Invoke-Compare $before $after
    } finally {
      Remove-Item -LiteralPath $made -Recurse -Force -ErrorAction SilentlyContinue
    }
    $okLine = ($r.Lines.Count -ge 2 -and $r.Lines[1].StartsWith('+ TEMP 資料夾: leftover_by_probe '))
    New-SeCheck 'c TempRoot 新建資料夾 → 差異筆數 1、exit 1' ($r.Code -eq 1 -and $r.Lines[0] -eq '差異筆數: 1' -and $okLine) "code=$($r.Code) out=$($r.Text)"
  }

  # d. -ExtraDirs 底下新建資料夾 → 差異 1
  Invoke-Scenario {
    $before = Join-Path $dirs.Snap 'cd_before.json'; $after = Join-Path $dirs.Snap 'cd_after.json'
    $null = Invoke-Snap $before @($dirs.Extra)
    $made = Join-Path $dirs.Extra 'new_by_probe'
    New-Item -ItemType Directory -Path $made -Force | Out-Null
    try {
      $null = Invoke-Snap $after @($dirs.Extra)
      $r = Invoke-Compare $before $after
    } finally {
      Remove-Item -LiteralPath $made -Recurse -Force -ErrorAction SilentlyContinue
    }
    $okLine = ($r.Lines.Count -ge 2 -and $r.Lines[1].StartsWith('+ 額外目錄 ') -and $r.Lines[1].Contains('[D] new_by_probe '))
    New-SeCheck 'd ExtraDirs 新建資料夾 → 差異筆數 1、exit 1' ($r.Code -eq 1 -and $r.Lines[0] -eq '差異筆數: 1' -and $okLine) "code=$($r.Code) out=$($r.Text)"
  }

  # e. 命令列含沙盒路徑的行程:出現 → 差異 1;結束 → 差異 0
  Invoke-Scenario {
    $before = Join-Path $dirs.Snap 'ce_before.json'; $running = Join-Path $dirs.Snap 'ce_running.json'; $gone = Join-Path $dirs.Snap 'ce_gone.json'
    $null = Invoke-Snap $before
    try {
      $script:spawned = Start-Process -FilePath 'pwsh' -ArgumentList @('-NoProfile', '-Command', ('"Start-Sleep -Seconds 120 # ' + $dirs.Sandbox + '"')) -WindowStyle Hidden -PassThru
      $spawnedId = $script:spawned.Id
      $null = Invoke-Snap $running
      $r1 = Invoke-Compare $before $running
    } finally {
      if ($script:spawned) {
        Stop-Process -Id $script:spawned.Id -Force -ErrorAction SilentlyContinue
        $null = $script:spawned.WaitForExit(10000)
        $script:spawned = $null
      }
    }
    $null = Invoke-Snap $gone
    $r2 = Invoke-Compare $before $gone
    $okLine = ($r1.Lines.Count -ge 2 -and $r1.Lines[1].StartsWith("+ 行程: PID=$spawnedId pwsh.exe "))
    New-SeCheck 'e 命令列含沙盒路徑的行程 → 出現時差異 1、結束後差異 0' ($r1.Code -eq 1 -and $r1.Lines[0] -eq '差異筆數: 1' -and $okLine -and $r2.Code -eq 0 -and $r2.Lines[0] -eq '差異筆數: 0') "r1=$($r1.Text) | r2=$($r2.Text)"
  }

  # f. subst:對應一個沒用過的磁碟代號 → 差異 1;解除後 → 差異 0
  Invoke-Scenario {
    $used = @([IO.DriveInfo]::GetDrives() | ForEach-Object { $_.Name.Substring(0, 1).ToUpper() })
    $free = $null
    foreach ($candidate in [char[]]'ZYXWVUTSRQ') { if ($used -notcontains [string]$candidate) { $free = $candidate; break } }
    if (-not $free) { return New-SeCheck 'f subst 新增對應 → 差異 1、解除後差異 0' $false '找不到可用的磁碟代號' }
    $letter = "${free}:"
    $before = Join-Path $dirs.Snap 'cf_before.json'; $mapped = Join-Path $dirs.Snap 'cf_mapped.json'; $gone = Join-Path $dirs.Snap 'cf_gone.json'
    $null = Invoke-Snap $before
    try {
      & subst.exe $letter $dirs.Extra | Out-Null
      $script:substLetter = $letter
      $null = Invoke-Snap $mapped
      $r1 = Invoke-Compare $before $mapped
    } finally {
      if ($script:substLetter) { & subst.exe $script:substLetter /d | Out-Null; $script:substLetter = $null }
    }
    $null = Invoke-Snap $gone
    $r2 = Invoke-Compare $before $gone
    $okLine = ($r1.Lines.Count -ge 2 -and $r1.Lines[1].StartsWith("+ subst: $letter"))
    New-SeCheck 'f subst 新增對應 → 差異 1、解除後差異 0' ($r1.Code -eq 1 -and $r1.Lines[0] -eq '差異筆數: 1' -and $okLine -and $r2.Code -eq 0 -and $r2.Lines[0] -eq '差異筆數: 0') "r1=$($r1.Text) | r2=$($r2.Text)"
  }

  # g. -Compare 只讀:比對前後工作目錄的檔案清單不變;壞輸入 exit 2
  $fa = Join-Path $dirs.Snap 'cg_a.json'; $fb = Join-Path $dirs.Snap 'cg_b.json'
  $null = Invoke-Snap $fa; $null = Invoke-Snap $fb
  $listBefore = Get-WorkFileList
  $null = Invoke-Compare $fa $fb
  $listAfter = Get-WorkFileList
  Write-Check (New-SeCheck 'g -Compare 不寫任何檔(工作目錄檔案清單前後一致)' ($listBefore -eq $listAfter) '檔案清單有變動')

  $null = & pwsh -NoProfile -File $snapScript -Compare (Join-Path $dirs.Snap 'no_such.json') $fb 2>&1
  Write-Check (New-SeCheck 'g2 -Compare 檔案不存在 → exit 2' ($LASTEXITCODE -eq 2) "code=$LASTEXITCODE")
  $null = & pwsh -NoProfile -File $snapScript -Compare $fa 2>&1
  Write-Check (New-SeCheck 'g3 -Compare 少一個檔名 → exit 2' ($LASTEXITCODE -eq 2) "code=$LASTEXITCODE")

  # h. 手寫最小快照做 -Compare(不經快照模式,內容固定,所以不重試、各跑一次)。專抓 Get-SeKeys 回傳集合被 PowerShell 展開:
  #    某類為空 → 回傳 null、-Compare 噴 exit 2;恰好 1 項 → 回傳字串、.Contains 變子字串比對。
  $hEmpty = '{"schema":1,"taken":"2026-01-01T00:00:00Z","sandbox":"","project":"","tempRoot":"","listeners":[],"processes":[],"subst":[],"tempDirs":[],"extraDirs":[]}'
  $hListen = '{"schema":1,"taken":"2026-01-01T00:00:00Z","sandbox":"","project":"","tempRoot":"","listeners":[{"port":8080,"pid":1234,"process":"probe"}],"processes":[],"subst":[],"tempDirs":[],"extraDirs":[]}'
  $hSubstLong = '{"schema":1,"taken":"2026-01-01T00:00:00Z","sandbox":"","project":"","tempRoot":"","listeners":[],"processes":[],"subst":["Z:\\: => C:\\abcdef"],"tempDirs":[],"extraDirs":[]}'
  $hSubstShort = '{"schema":1,"taken":"2026-01-01T00:00:00Z","sandbox":"","project":"","tempRoot":"","listeners":[],"processes":[],"subst":["Z:\\: => C:\\abc"],"tempDirs":[],"extraDirs":[]}'
  $hTempOne = '{"schema":1,"taken":"2026-01-01T00:00:00Z","sandbox":"","project":"","tempRoot":"","listeners":[],"processes":[],"subst":[],"tempDirs":[{"name":"abc","type":"D","createdTicks":638000000000000000}],"extraDirs":[]}'
  $hFiles = @{}
  foreach ($pair in @(@('empty', $hEmpty), @('listen', $hListen), @('substlong', $hSubstLong), @('substshort', $hSubstShort), @('tempone', $hTempOne))) {
    $hFiles[$pair[0]] = Join-Path $dirs.Snap ('ch_' + $pair[0] + '.json')
    [System.IO.File]::WriteAllText($hFiles[$pair[0]], $pair[1], (New-Object System.Text.UTF8Encoding($false)))
  }

  $r = Invoke-Compare $hFiles['empty'] $hFiles['empty']
  Write-Check (New-SeCheck 'h1 手寫快照:兩份各類都是空陣列 → 差異筆數 0、exit 0' ($r.Code -eq 0 -and $r.Lines.Count -eq 1 -and $r.Lines[0] -eq '差異筆數: 0') "code=$($r.Code) out=$($r.Text)")

  $r = Invoke-Compare $hFiles['empty'] $hFiles['listen']
  Write-Check (New-SeCheck 'h2 手寫快照:前空、後 listeners 1 項 → 差異筆數 1、exit 1' ($r.Code -eq 1 -and $r.Lines.Count -eq 2 -and $r.Lines[0] -eq '差異筆數: 1' -and $r.Lines[1] -eq '+ 監聽埠: 8080 PID=1234 probe') "code=$($r.Code) out=$($r.Text)")

  $r = Invoke-Compare $hFiles['substlong'] $hFiles['substshort']
  Write-Check (New-SeCheck 'h3 手寫快照:subst 前後各 1 項、後者是前者子字串 → 差異筆數 2(一增一刪)、exit 1' ($r.Code -eq 1 -and $r.Lines.Count -eq 3 -and $r.Lines[0] -eq '差異筆數: 2' -and $r.Lines[1] -eq '+ subst: Z:\: => C:\abc' -and $r.Lines[2] -eq '- subst: Z:\: => C:\abcdef') "code=$($r.Code) out=$($r.Text)")

  $r = Invoke-Compare $hFiles['tempone'] $hFiles['tempone']
  Write-Check (New-SeCheck 'h4 手寫快照:tempDirs 前後各 1 項且完全相同 → 差異筆數 0、exit 0' ($r.Code -eq 0 -and $r.Lines.Count -eq 1 -and $r.Lines[0] -eq '差異筆數: 0') "code=$($r.Code) out=$($r.Text)")
} finally {
  Stop-TestListener
  if ($script:spawned) { Stop-Process -Id $script:spawned.Id -Force -ErrorAction SilentlyContinue; $script:spawned = $null }
  if ($script:substLetter) { & subst.exe $script:substLetter /d | Out-Null; $script:substLetter = $null }
}

# 收尾:不殘留監聽埠、subst 對應和暫存資料夾
$leftPort = $false
if ($script:lastPort -gt 0) { $leftPort = [bool](Get-NetTCPConnection -State Listen -LocalPort $script:lastPort -ErrorAction SilentlyContinue) }
Write-Check (New-SeCheck 'z1 測試結束後沒有殘留監聽埠' (-not $leftPort) "port=$($script:lastPort) 仍在監聽")
$leftSubst = @(& subst.exe 2>&1 | Where-Object { "$_" -like "*$($dirs.Extra)*" }).Count
Write-Check (New-SeCheck 'z2 測試結束後沒有殘留 subst 對應' ($leftSubst -eq 0) "殘留 $leftSubst 筆")
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
Write-Check (New-SeCheck 'z3 測試結束後暫存資料夾已刪除' (-not (Test-Path -LiteralPath $work)) $work)

Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $script:pass, $script:fail)
if ($script:fail -gt 0) { exit 1 }
exit 0
