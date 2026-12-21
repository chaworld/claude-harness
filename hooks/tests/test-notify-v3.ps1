# test-notify-v3.ps1
# notify-phone.ps1 v3（Discord webhook 為預設後端，LINE 保留為 fallback）的回歸測試。
# 以 test-notify-v2.ps1 為藍本：全程 DRYRUN + 隔離的 quota 檔，絕不發送真訊息、
# 絕不污染正式 line-quota.json、絕不寫入假的「真送成功」紀錄。
#
# 兩大區塊：
#   L 系列（Legacy/LINE 回歸）：把 v2 全部 19 個案例原樣搬過來，明確指定
#     NOTIFY_PROVIDER=line，驗證 v3 腳本在 LINE 模式下與 v2 行為完全一致
#     （含新舊環境變數名 fallback：LINE_NOTIFY_DRYRUN / LINE_NOTIFY_ENABLED /
#     LINE_NOTIFY_PUSH_PROGRESS / LINE_SUBAGENT_WHITELIST 這些舊名稱本身就是
#     fallback 路徑，此區塊等於同時回歸測試新舊命名相容性）。
#   D 系列（Discord 新增）：provider 路由、預設值、憑證檢查修正（不再無條件檢查
#     LINE 憑證）、未知 provider、〔推播〕標記、LINE-only 額度邏輯排除、
#     各狀態 embed 顏色、新舊環境變數優先序。

$ErrorActionPreference = 'Continue'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$HookScript    = 'C:\Users\USER\.claude\hooks\notify-phone.ps1'
$RealLog       = 'C:\Users\USER\.claude\hooks\notify-phone.log'
$TestDir       = 'C:\Users\USER\.claude\hooks\tests'
$TestLog       = Join-Path $TestDir 'test-notify-v3.log'
$QuotaTestFile = Join-Path $TestDir 'quota-test-v3.json'
$FakeWebhook   = 'https://discord.com/api/webhooks/FAKE/FAKE'

if (-not (Test-Path -LiteralPath $TestDir)) { New-Item -ItemType Directory -Path $TestDir | Out-Null }
if (Test-Path -LiteralPath $TestLog) { Remove-Item -LiteralPath $TestLog -Force }

$script:PassCount = 0
$script:FailCount = 0
$script:FailedCases = @()

function Write-TLog {
    param([string]$Text)
    Add-Content -LiteralPath $TestLog -Value $Text -Encoding UTF8
}

function Reset-Quota {
    param([int]$Count = 0)
    $month = (Get-Date).ToString('yyyy-MM')
    $obj = [PSCustomObject]@{ month = $month; count = $Count }
    ($obj | ConvertTo-Json) | Set-Content -LiteralPath $QuotaTestFile -Encoding UTF8
}

function Remove-Quota {
    if (Test-Path -LiteralPath $QuotaTestFile) { Remove-Item -LiteralPath $QuotaTestFile -Force }
}

$AllEnvKeys = @(
    'LINE_CHANNEL_TOKEN', 'LINE_USER_ID', 'LINE_NOTIFY_ENABLED', 'LINE_NOTIFY_DRYRUN',
    'LINE_QUOTA_FILE', 'LINE_MONTHLY_LIMIT', 'LINE_NOTIFY_PUSH_PROGRESS', 'LINE_SUBAGENT_WHITELIST',
    'DISCORD_WEBHOOK_URL', 'NOTIFY_PROVIDER', 'NOTIFY_ENABLED', 'NOTIFY_DRYRUN',
    'NOTIFY_PUSH_PROGRESS', 'NOTIFY_SUBAGENT_WHITELIST'
)

# 預設值：討論預設路徑（provider 未設 -> discord），永遠強制 DRYRUN，避免任何案例意外真送。
function Set-TestEnv {
    param([hashtable]$Overrides = @{})
    $defaults = @{
        LINE_CHANNEL_TOKEN        = $null
        LINE_USER_ID              = $null
        LINE_NOTIFY_ENABLED       = $null
        LINE_NOTIFY_DRYRUN        = $null
        LINE_QUOTA_FILE           = $QuotaTestFile
        LINE_MONTHLY_LIMIT        = $null
        LINE_NOTIFY_PUSH_PROGRESS = $null
        LINE_SUBAGENT_WHITELIST   = $null
        DISCORD_WEBHOOK_URL       = $FakeWebhook
        NOTIFY_PROVIDER           = $null
        NOTIFY_ENABLED            = $null
        NOTIFY_DRYRUN             = '1'
        NOTIFY_PUSH_PROGRESS      = $null
        NOTIFY_SUBAGENT_WHITELIST = $null
    }
    foreach ($k in $AllEnvKeys) {
        $val = if ($Overrides.ContainsKey($k)) { $Overrides[$k] } else { $defaults[$k] }
        [Environment]::SetEnvironmentVariable($k, $val, 'Process')
    }
}

# 合併兩個 hashtable，Override 優先。用來把「這一區塊的共同前提」跟「單一案例的差異」分開寫。
function Merge-Hash {
    param([hashtable]$Base, [hashtable]$Override = @{})
    $merged = @{}
    foreach ($k in $Base.Keys) { $merged[$k] = $Base[$k] }
    foreach ($k in $Override.Keys) { $merged[$k] = $Override[$k] }
    return $merged
}

# L 系列共同前提：明確切回 LINE、假憑證、用「舊名稱」驅動 dryrun（NOTIFY_DRYRUN 留空，
# 逼腳本走 LINE_NOTIFY_DRYRUN fallback），同時不設 DISCORD_WEBHOOK_URL 證明 LINE 模式不需要它。
$LineBase = @{
    NOTIFY_PROVIDER     = 'line'
    DISCORD_WEBHOOK_URL = $null
    LINE_CHANNEL_TOKEN  = 'test-dummy-token'
    LINE_USER_ID        = 'test-dummy-user'
    LINE_NOTIFY_DRYRUN  = '1'
    NOTIFY_DRYRUN       = $null
    LINE_QUOTA_FILE     = $QuotaTestFile
}

function Get-LogLineCount {
    if (Test-Path -LiteralPath $RealLog) { return @(Get-Content -LiteralPath $RealLog).Count } else { return 0 }
}

function Get-NewLogLines {
    param([int]$Before)
    if (-not (Test-Path -LiteralPath $RealLog)) { return @() }
    $all = @(Get-Content -LiteralPath $RealLog)
    if ($all.Count -le $Before) { return @() }
    return $all[$Before..($all.Count - 1)]
}

function Invoke-HookWithJson {
    param([string]$JsonText)
    $before = Get-LogLineCount
    $JsonText | & pwsh -NoProfile -ExecutionPolicy Bypass -File $HookScript
    $exitCode = $LASTEXITCODE
    $newLines = Get-NewLogLines -Before $before
    return @{ ExitCode = $exitCode; NewLines = $newLines }
}

function Record-Verdict {
    param([string]$Id, [bool]$Passed)
    if ($Passed) { $script:PassCount++ } else { $script:FailCount++; $script:FailedCases += $Id }
}

function Test-Case {
    param(
        [string]$Id,
        [string]$Description,
        [string]$JsonText,
        [hashtable]$EnvOverrides = @{},
        [int]$QuotaCount = 0,
        [string[]]$Required = @(),
        [string[]]$Forbidden = @(),
        [int]$ExpectedExit = 0
    )
    Reset-Quota -Count $QuotaCount
    Set-TestEnv -Overrides $EnvOverrides

    $r = Invoke-HookWithJson -JsonText $JsonText
    $joined = ($r.NewLines -join "`n")

    $failReasons = @()
    if ($r.ExitCode -ne $ExpectedExit) {
        $failReasons += "exit code $($r.ExitCode) != expected $ExpectedExit"
    }
    foreach ($req in $Required) {
        if (-not $joined.Contains($req)) { $failReasons += "missing required text: [$req]" }
    }
    foreach ($f in $Forbidden) {
        if ($joined.Contains($f)) { $failReasons += "contains forbidden text: [$f]" }
    }

    $verdict = if ($failReasons.Count -eq 0) { 'PASS' } else { 'FAIL' }
    Record-Verdict -Id $Id -Passed ($verdict -eq 'PASS')

    $overridesText = (@($EnvOverrides.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })) -join '; '

    Write-TLog "==== Case $Id : $Description ===="
    Write-TLog "Input JSON: $JsonText"
    Write-TLog "Env overrides: $overridesText"
    Write-TLog "Quota preset count: $QuotaCount"
    Write-TLog "Required: $($Required -join ' | ')"
    if ($Forbidden.Count -gt 0) { Write-TLog "Forbidden: $($Forbidden -join ' | ')" }
    Write-TLog "Actual exit code: $($r.ExitCode)"
    Write-TLog "Actual new log lines:"
    if ($r.NewLines.Count -eq 0) { Write-TLog "  (none)" } else { $r.NewLines | ForEach-Object { Write-TLog "  $_" } }
    if ($failReasons.Count -gt 0) { Write-TLog "Fail reasons: $($failReasons -join ' ; ')" }
    Write-TLog "VERDICT: $verdict"
    Write-TLog ""
}

# ===========================================================================
# L 系列：v2 全部 19 案例搬過來，NOTIFY_PROVIDER=line，驗證 v3 對 LINE 模式無回歸。
# ===========================================================================

# L1: Stop + 前墊雜訊 + ✅ 標記 -> 推播
$l1Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = "這是雜訊第一行，描述進度細節。`n這是雜訊第二行，繼續鋪陳過程。`n這是雜訊第三行，還在講背景。`n〔LINE〕✅ 體操辨識上線，verifier PASS(10/10)"
}
$l1Json = $l1Obj | ConvertTo-Json -Depth 5
Test-Case -Id "L1" -Description "Stop + 前墊雜訊 + ✅ 標記 -> 推播（provider=line）" `
    -JsonText $l1Json `
    -EnvOverrides $LineBase `
    -Required @('dryrun', 'event=Stop', 'provider=line', '✅ 完成｜Desktop', '體操辨識上線', 'color=3066993')

# L2a: Stop + ⏳ 標記，無 PUSH_PROGRESS -> skip: progress_tier
$l2Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕⏳ 實作者已派出'
}
$l2Json = $l2Obj | ConvertTo-Json -Depth 5
Test-Case -Id "L2a" -Description "Stop + ⏳ 標記，無 PUSH_PROGRESS -> skip: progress_tier" `
    -JsonText $l2Json `
    -EnvOverrides $LineBase `
    -Required @('skip: progress_tier', 'event=Stop') `
    -Forbidden @('dryrun')

# L2b: 同 JSON，舊名 LINE_NOTIFY_PUSH_PROGRESS=1 -> 推播（fallback 回歸）
Test-Case -Id "L2b" -Description "Stop + ⏳ 標記，LINE_NOTIFY_PUSH_PROGRESS=1(舊名) -> 推播" `
    -JsonText $l2Json `
    -EnvOverrides (Merge-Hash $LineBase @{ LINE_NOTIFY_PUSH_PROGRESS = '1' }) `
    -Required @('dryrun', '⏳ 進行中｜')

# L3: Stop 無標記行 -> skip: no_marker
$l3Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '這是一段一般的長回覆，沒有任何標記，純粹描述完成的工作內容與後續建議，用來測試 no_marker 分支是否正確略過推播，長度也刻意拉長超過原本 min_chars 門檻以確認該邏輯已整段移除不再影響判斷。'
}
Test-Case -Id "L3" -Description "Stop 無標記行 -> skip: no_marker" `
    -JsonText ($l3Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('skip: no_marker', 'event=Stop') `
    -Forbidden @('dryrun')

# L4a: Stop + 💬 標記
$l4aObj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕💬 要不要現在部署到正式環境？'
}
Test-Case -Id "L4a" -Description "Stop + 💬 標記 -> 等你決定" `
    -JsonText ($l4aObj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('dryrun', '💬 等你決定｜', 'color=15844367')

# L4b: Stop + ❌ 標記
$l4bObj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕❌ 建置失敗，卡在相依套件版本衝突'
}
Test-Case -Id "L4b" -Description "Stop + ❌ 標記 -> 卡關" `
    -JsonText ($l4bObj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('dryrun', '❌ 卡關｜', 'color=15158332')

# L5: markdown 清洗
$l5Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕✅ **粗體測試** `code片段` 詳見 [連結文字](https://example.com/x)'
}
Test-Case -Id "L5" -Description "Stop + markdown 清洗（**/`/連結）" `
    -JsonText ($l5Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('dryrun', '連結文字') `
    -Forbidden @('**', '`code', 'https://example.com/x')

# L6: Notification permission_prompt
$l6Obj = @{
    hook_event_name = 'Notification'
    notification_type = 'permission_prompt'
    message = 'Claude needs your permission to use Bash'
    cwd = 'C:\Users\USER\Desktop'
}
Test-Case -Id "L6" -Description "Notification permission_prompt -> 需要確認" `
    -JsonText ($l6Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('dryrun', '🔐 需要確認｜', 'Claude needs your permission to use Bash', 'color=3447003')

# L7: Notification idle_prompt
$l7Obj = @{
    hook_event_name = 'Notification'
    notification_type = 'idle_prompt'
    message = 'Claude 正在等待輸入'
    cwd = 'C:\Users\USER\Desktop'
}
Test-Case -Id "L7" -Description "Notification idle_prompt -> skip: notification_type（不推播）" `
    -JsonText ($l7Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('skip: notification_type', 'event=Notification') `
    -Forbidden @('dryrun')

# L7b（bonus）: idle_prompt 空 message -> 同樣 skip
$l7bObj = @{
    hook_event_name = 'Notification'
    notification_type = 'idle_prompt'
    message = ''
    cwd = 'C:\Users\USER\Desktop'
}
Test-Case -Id "L7b" -Description "Notification idle_prompt 空 message -> skip: notification_type（不推播）" `
    -JsonText ($l7bObj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('skip: notification_type', 'event=Notification') `
    -Forbidden @('dryrun')

# L8: Notification 其他 type -> skip
$l8Obj = @{
    hook_event_name = 'Notification'
    notification_type = 'auth_success'
    message = 'ok'
    cwd = 'C:\Users\USER\Desktop'
}
Test-Case -Id "L8" -Description "Notification notification_type=auth_success -> skip" `
    -JsonText ($l8Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('skip: notification_type', 'event=Notification') `
    -Forbidden @('dryrun')

# L9a: SubagentStop agent_type=verifier（預設不推）
$l9aObj = @{
    hook_event_name = 'SubagentStop'
    agent_type = 'verifier'
    agent_id = 'sub-001'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '**驗收**完成，全數 `PASS`，詳見 [報告](https://x)'
}
Test-Case -Id "L9a" -Description "SubagentStop agent_type=verifier 預設 -> skip: subagent_type（預設不推）" `
    -JsonText ($l9aObj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('skip: subagent_type', 'event=SubagentStop') `
    -Forbidden @('dryrun')

# L9b: SubagentStop agent_type=scout（不在白名單）
$l9bObj = @{
    hook_event_name = 'SubagentStop'
    agent_type = 'scout'
    agent_id = 'sub-002'
    cwd = 'C:\Users\USER\Desktop'
}
Test-Case -Id "L9b" -Description "SubagentStop agent_type=scout -> skip: subagent_type" `
    -JsonText ($l9bObj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('skip: subagent_type', 'event=SubagentStop') `
    -Forbidden @('dryrun')

# L9c: 舊名 LINE_SUBAGENT_WHITELIST=verifier -> 仍可開回推播（fallback 回歸）
Test-Case -Id "L9c" -Description "SubagentStop LINE_SUBAGENT_WHITELIST=verifier(舊名) -> 推播且附清洗摘要" `
    -JsonText ($l9aObj | ConvertTo-Json -Depth 5) `
    -EnvOverrides (Merge-Hash $LineBase @{ LINE_SUBAGENT_WHITELIST = 'verifier' }) `
    -Required @('dryrun', '🤖 Subagent 完成｜', 'verifier', 'color=10181046') `
    -Forbidden @('**', '`PASS')

# L10: StopFailure
$l10Obj = @{
    hook_event_name = 'StopFailure'
    cwd = 'C:\Users\USER\Desktop'
}
Test-Case -Id "L10" -Description "StopFailure -> 異常終止" `
    -JsonText ($l10Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('dryrun', '❌ 異常終止｜', 'color=15158332')

# L11: 額度尾註（重用 L1 JSON，quota 預置 count=150，limit 用預設 180）
Test-Case -Id "L11" -Description "額度尾註：count=150 -> (本月 151/180)" `
    -JsonText $l1Json `
    -EnvOverrides $LineBase `
    -QuotaCount 150 `
    -Required @('dryrun', '（本月 151/180）')

# L12a: 壞 JSON stdin（provider 路由之前就失敗，不需憑證）
Remove-Quota
Set-TestEnv -Overrides @{}
$badJson = '{ this is : not valid json'
$before = Get-LogLineCount
$badJson | & pwsh -NoProfile -ExecutionPolicy Bypass -File $HookScript
$exitCodeBad = $LASTEXITCODE
$newLinesBad = Get-NewLogLines -Before $before
$joinedBad = ($newLinesBad -join "`n")
$failReasonsBad = @()
if ($exitCodeBad -ne 0) { $failReasonsBad += "exit code $exitCodeBad != 0" }
if (-not $joinedBad.Contains('error: stdin JSON parse failed')) { $failReasonsBad += 'missing required text: [error: stdin JSON parse failed]' }
Record-Verdict -Id "L12a" -Passed ($failReasonsBad.Count -eq 0)
Write-TLog "==== Case L12a : 壞 JSON stdin -> error: stdin JSON parse failed ===="
Write-TLog "Input JSON: $badJson"
Write-TLog "Required: error: stdin JSON parse failed"
Write-TLog "Actual exit code: $exitCodeBad"
Write-TLog "Actual new log lines:"
if ($newLinesBad.Count -eq 0) { Write-TLog "  (none)" } else { $newLinesBad | ForEach-Object { Write-TLog "  $_" } }
if ($failReasonsBad.Count -gt 0) { Write-TLog "Fail reasons: $($failReasonsBad -join ' ; ')" }
Write-TLog "VERDICT: $(if ($failReasonsBad.Count -eq 0) { 'PASS' } else { 'FAIL' })"
Write-TLog ""

# L12b: L1 案例在 chcp 950 console 下重跑（Big5 坑迴歸，LINE 模式，〔LINE〕標記）
Reset-Quota -Count 0
Set-TestEnv -Overrides $LineBase
$l1FileForChcp = Join-Path $TestDir 'l1-for-chcp950.json'
[System.IO.File]::WriteAllText($l1FileForChcp, $l1Json, [System.Text.UTF8Encoding]::new($false))
$before = Get-LogLineCount
$cmdLine = "chcp 950 >nul && type `"$l1FileForChcp`" | pwsh -NoProfile -ExecutionPolicy Bypass -File `"$HookScript`""
cmd /c $cmdLine
$newLinesChcp = Get-NewLogLines -Before $before
$joinedChcp = ($newLinesChcp -join "`n")
$failReasonsChcp = @()
foreach ($req in @('dryrun', 'provider=line', '✅ 完成｜Desktop', '體操辨識上線')) {
    if (-not $joinedChcp.Contains($req)) { $failReasonsChcp += "missing required text: [$req]" }
}
Record-Verdict -Id "L12b" -Passed ($failReasonsChcp.Count -eq 0)
Write-TLog "==== Case L12b : chcp 950 下重跑 L1（Big5 坑迴歸，LINE 模式） ===="
Write-TLog "Input JSON (via file, piped through cmd 'type' under chcp 950): $l1FileForChcp"
Write-TLog "Required: dryrun | provider=line | ✅ 完成｜Desktop | 體操辨識上線"
Write-TLog "Actual new log lines:"
if ($newLinesChcp.Count -eq 0) { Write-TLog "  (none)" } else { $newLinesChcp | ForEach-Object { Write-TLog "  $_" } }
if ($failReasonsChcp.Count -gt 0) { Write-TLog "Fail reasons: $($failReasonsChcp -join ' ; ')" }
Write-TLog "VERDICT: $(if ($failReasonsChcp.Count -eq 0) { 'PASS' } else { 'FAIL' })"
Write-TLog ""

# L-disabled: 舊名 LINE_NOTIFY_ENABLED=0 -> 總開關擋下（fallback 回歸）
$lDisabledObj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕✅ 應該被總開關擋下'
}
Test-Case -Id "L-disabled" -Description "LINE_NOTIFY_ENABLED=0(舊名) -> skip: disabled" `
    -JsonText ($lDisabledObj | ConvertTo-Json -Depth 5) `
    -EnvOverrides (Merge-Hash $LineBase @{ LINE_NOTIFY_ENABLED = '0' }) `
    -Required @('skip: disabled') `
    -Forbidden @('dryrun')

# ===========================================================================
# D 系列：Discord 新增行為
# ===========================================================================

# D1: NOTIFY_PROVIDER 未設 -> 走 discord（預設）
$d1Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕✅ D1 預設走 discord'
}
Test-Case -Id "D1" -Description "NOTIFY_PROVIDER 未設 -> 預設 discord" `
    -JsonText ($d1Obj | ConvertTo-Json -Depth 5) `
    -Required @('dryrun', 'provider=discord', '✅ 完成｜Desktop', 'D1 預設走 discord') `
    -Forbidden @('missing credentials')

# D2: 只有 DISCORD_WEBHOOK_URL，完全沒有 LINE 憑證 -> 仍能正常推（坑2迴歸）
$d2Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕✅ D2 沒有 LINE 憑證也該過'
}
Test-Case -Id "D2" -Description "只有 DISCORD_WEBHOOK_URL，無 LINE 憑證 -> 仍正常推播" `
    -JsonText ($d2Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides @{ LINE_CHANNEL_TOKEN = $null; LINE_USER_ID = $null } `
    -Required @('dryrun', 'provider=discord', 'D2 沒有 LINE 憑證也該過') `
    -Forbidden @('missing credentials')

# D3: NOTIFY_PROVIDER=discord 但缺 DISCORD_WEBHOOK_URL -> error: missing credentials (discord webhook)
# 這台機器的 User 層登錄檔已由指揮官寫入正式 DISCORD_WEBHOOK_URL（見任務背景），
# Get-EnvValue 的 Process->User fallback 設計上就會在這裡撿到正式值，這不是 bug，
# 是既有 fallback 機制的預期行為 —— 但也代表本案例無法單靠清空 Process 層環境變數
# 就在「這台機器」重現出真正的「完全缺憑證」情境（不允許為了測試去改動 User 層變數）。
# 因此本案例採雙軌驗證：動態跑一次，若撿到正式憑證走向 dryrun 也視為可接受
# （因為此路徑本來就不該被視為 bug，且 NOTIFY_DRYRUN=1 保證仍不會真送）；
# 真正判定「憑證缺失分支邏輯是否存在」用靜態掃描腳本原始碼確認。
Reset-Quota -Count 0
Set-TestEnv -Overrides @{ NOTIFY_PROVIDER = 'discord'; DISCORD_WEBHOOK_URL = $null }
$d3Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕✅ D3 缺 webhook 應該被擋'
}
$d3Json = $d3Obj | ConvertTo-Json -Depth 5
$r3 = Invoke-HookWithJson -JsonText $d3Json
$joined3 = ($r3.NewLines -join "`n")
$scriptSource = Get-Content -LiteralPath $HookScript -Raw
$staticGuardOk = $scriptSource.Contains('error: missing credentials (discord webhook)') -and `
                 $scriptSource.Contains("IsNullOrEmpty(`$webhookUrl)")
$dynamicMissingHit = $joined3.Contains('error: missing credentials (discord webhook)')
$dynamicFallbackHit = $joined3.Contains('dryrun') -and $joined3.Contains('provider=discord')
$d3Pass = ($r3.ExitCode -eq 0) -and ($dynamicMissingHit -or ($dynamicFallbackHit -and $staticGuardOk))
Record-Verdict -Id "D3" -Passed $d3Pass
Write-TLog "==== Case D3 : NOTIFY_PROVIDER=discord 缺 DISCORD_WEBHOOK_URL -> error: missing credentials (discord webhook) ===="
Write-TLog "Input JSON: $d3Json"
Write-TLog "Note: 若此機器 User 層已設定正式 DISCORD_WEBHOOK_URL，Process 層清空後仍可能透過既有"
Write-TLog "      fallback 撿到正式值而走 dryrun；此為既有機制的預期行為，非本案例要抓的 bug。"
Write-TLog "      本案例改採雙軌判定，見下方 dynamicMissingHit / dynamicFallbackHit / staticGuardOk。"
Write-TLog "dynamicMissingHit (log 直接出現 missing credentials): $dynamicMissingHit"
Write-TLog "dynamicFallbackHit (log 顯示 dryrun+provider=discord，可能撿到正式憑證): $dynamicFallbackHit"
Write-TLog "staticGuardOk (腳本原始碼確實存在缺憑證分支與正確錯誤文字): $staticGuardOk"
Write-TLog "Actual exit code: $($r3.ExitCode)"
Write-TLog "Actual new log lines:"
if ($r3.NewLines.Count -eq 0) { Write-TLog "  (none)" } else { $r3.NewLines | ForEach-Object { Write-TLog "  $_" } }
Write-TLog "VERDICT: $(if ($d3Pass) { 'PASS' } else { 'FAIL' })"
Write-TLog ""

# D4: NOTIFY_PROVIDER=line + LINE 憑證齊全 -> 行為與 v2 一致（含額度尾註）
Test-Case -Id "D4" -Description "NOTIFY_PROVIDER=line + LINE 憑證齊全 -> 與 v2 行為一致（額度尾註）" `
    -JsonText $l1Json `
    -EnvOverrides $LineBase `
    -QuotaCount 150 `
    -Required @('dryrun', 'provider=line', '（本月 151/180）', '✅ 完成｜Desktop')

# D5: NOTIFY_PROVIDER=xxx 亂值 -> error: unknown provider
$d5Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕✅ 不該被推播（provider 錯誤）'
}
Test-Case -Id "D5" -Description "NOTIFY_PROVIDER=xxx 亂值 -> error: unknown provider" `
    -JsonText ($d5Obj | ConvertTo-Json -Depth 5) `
    -EnvOverrides @{ NOTIFY_PROVIDER = 'xxx' } `
    -Required @('error: unknown provider=xxx') `
    -Forbidden @('dryrun')

# D6: 〔推播〕✅ 標記可被辨識，與〔LINE〕✅ 等效（discord 預設路徑）
$d6Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = "一些前置說明文字。`n〔推播〕✅ 新標記前綴測試"
}
Test-Case -Id "D6" -Description "〔推播〕✅ 標記與〔LINE〕等效 -> 推播" `
    -JsonText ($d6Obj | ConvertTo-Json -Depth 5) `
    -Required @('dryrun', 'provider=discord', '✅ 完成｜Desktop', '新標記前綴測試', 'color=3066993')

# D6b: 〔推播〕❌ 標記（LINE 模式）也能辨識，證明兩種前綴在兩種 provider 下都等效
Test-Case -Id "D6b" -Description "〔推播〕❌ 標記（provider=line）-> 卡關" `
    -JsonText (@{ hook_event_name = 'Stop'; cwd = 'C:\Users\USER\Desktop'; last_assistant_message = '〔推播〕❌ 新標記在 LINE 模式也該過' } | ConvertTo-Json -Depth 5) `
    -EnvOverrides $LineBase `
    -Required @('dryrun', 'provider=line', '❌ 卡關｜', '新標記在 LINE 模式也該過')

# D7: discord 模式下 quota 檔完全不被讀寫，訊息也不帶「(本月...)」尾註
Remove-Quota
Reset-Quota -Count 179   # 若被當成 LINE 額度來算，這個 count 會直接觸發尾註甚至 skip: quota
Set-TestEnv -Overrides @{}
$quotaBefore = Get-Content -LiteralPath $QuotaTestFile -Raw
$d7Obj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔LINE〕✅ D7 discord 不應該碰 quota 檔'
}
$r7 = Invoke-HookWithJson -JsonText ($d7Obj | ConvertTo-Json -Depth 5)
$joined7 = ($r7.NewLines -join "`n")
$quotaAfter = Get-Content -LiteralPath $QuotaTestFile -Raw
$quotaUntouched = ($quotaBefore -eq $quotaAfter)
$noSuffix = -not $joined7.Contains('（本月')
$noQuotaSkip = -not $joined7.Contains('skip: quota')
$hasDryrun = $joined7.Contains('dryrun') -and $joined7.Contains('provider=discord')
$d7Pass = ($r7.ExitCode -eq 0) -and $quotaUntouched -and $noSuffix -and $noQuotaSkip -and $hasDryrun
Record-Verdict -Id "D7" -Passed $d7Pass
Write-TLog "==== Case D7 : discord 模式 -> quota 檔不讀不寫、訊息無額度尾註 ===="
Write-TLog "Quota file before: $quotaBefore"
Write-TLog "Quota file after : $quotaAfter"
Write-TLog "quotaUntouched=$quotaUntouched noSuffix=$noSuffix noQuotaSkip=$noQuotaSkip hasDryrun=$hasDryrun"
Write-TLog "Actual exit code: $($r7.ExitCode)"
Write-TLog "Actual new log lines:"
if ($r7.NewLines.Count -eq 0) { Write-TLog "  (none)" } else { $r7.NewLines | ForEach-Object { Write-TLog "  $_" } }
Write-TLog "VERDICT: $(if ($d7Pass) { 'PASS' } else { 'FAIL' })"
Write-TLog ""

# D8: 各狀態 embed 顏色正確（透過 dryrun log 印出的 color= 值驗證）
Test-Case -Id "D8a" -Description "✅ 完成 -> color=3066993（綠）" `
    -JsonText (@{ hook_event_name = 'Stop'; cwd = 'C:\Users\USER\Desktop'; last_assistant_message = '〔LINE〕✅ 顏色測試綠' } | ConvertTo-Json -Depth 5) `
    -Required @('dryrun', 'color=3066993')

Test-Case -Id "D8b" -Description "❌ 卡關 -> color=15158332（紅）" `
    -JsonText (@{ hook_event_name = 'Stop'; cwd = 'C:\Users\USER\Desktop'; last_assistant_message = '〔LINE〕❌ 顏色測試紅' } | ConvertTo-Json -Depth 5) `
    -Required @('dryrun', 'color=15158332')

Test-Case -Id "D8c" -Description "💬 等你決定 -> color=15844367（黃）" `
    -JsonText (@{ hook_event_name = 'Stop'; cwd = 'C:\Users\USER\Desktop'; last_assistant_message = '〔LINE〕💬 顏色測試黃' } | ConvertTo-Json -Depth 5) `
    -Required @('dryrun', 'color=15844367')

Test-Case -Id "D8d" -Description "🔐 需要確認 -> color=3447003（藍）" `
    -JsonText (@{ hook_event_name = 'Notification'; notification_type = 'permission_prompt'; message = '顏色測試藍'; cwd = 'C:\Users\USER\Desktop' } | ConvertTo-Json -Depth 5) `
    -Required @('dryrun', 'color=3447003')

Test-Case -Id "D8e" -Description "🤖 Subagent 完成 -> color=10181046（紫）" `
    -JsonText (@{ hook_event_name = 'SubagentStop'; agent_type = 'verifier'; agent_id = 'sub-d8e'; cwd = 'C:\Users\USER\Desktop' } | ConvertTo-Json -Depth 5) `
    -EnvOverrides @{ NOTIFY_SUBAGENT_WHITELIST = 'verifier' } `
    -Required @('dryrun', 'color=10181046')

# D9: 新舊環境變數優先序 -> NOTIFY_DRYRUN=1、LINE_NOTIFY_DRYRUN 未設 -> 仍走 dryrun
Test-Case -Id "D9" -Description "NOTIFY_DRYRUN=1 且 LINE_NOTIFY_DRYRUN 未設 -> 仍走 dryrun（discord 模式）" `
    -JsonText (@{ hook_event_name = 'Stop'; cwd = 'C:\Users\USER\Desktop'; last_assistant_message = '〔LINE〕✅ D9 優先序測試' } | ConvertTo-Json -Depth 5) `
    -EnvOverrides @{ NOTIFY_DRYRUN = '1'; LINE_NOTIFY_DRYRUN = $null } `
    -Required @('dryrun', 'provider=discord', 'D9 優先序測試')

# D-chcp: 〔推播〕✅ 標記 + discord 預設路徑，在 chcp 950 console 下重跑（Big5 坑迴歸）
Set-TestEnv -Overrides @{}
$dChcpObj = @{
    hook_event_name = 'Stop'
    cwd = 'C:\Users\USER\Desktop'
    last_assistant_message = '〔推播〕✅ Big5 迴歸 discord 版'
}
$dChcpJson = $dChcpObj | ConvertTo-Json -Depth 5
$dChcpFile = Join-Path $TestDir 'd-chcp950.json'
[System.IO.File]::WriteAllText($dChcpFile, $dChcpJson, [System.Text.UTF8Encoding]::new($false))
$before = Get-LogLineCount
$cmdLine2 = "chcp 950 >nul && type `"$dChcpFile`" | pwsh -NoProfile -ExecutionPolicy Bypass -File `"$HookScript`""
cmd /c $cmdLine2
$newLinesDChcp = Get-NewLogLines -Before $before
$joinedDChcp = ($newLinesDChcp -join "`n")
$failReasonsDChcp = @()
foreach ($req in @('dryrun', 'provider=discord', '✅ 完成｜Desktop', 'Big5 迴歸 discord 版')) {
    if (-not $joinedDChcp.Contains($req)) { $failReasonsDChcp += "missing required text: [$req]" }
}
Record-Verdict -Id "D-chcp" -Passed ($failReasonsDChcp.Count -eq 0)
Write-TLog "==== Case D-chcp : chcp 950 下重跑〔推播〕標記 + discord 預設路徑（Big5 坑迴歸） ===="
Write-TLog "Input JSON (via file, piped through cmd 'type' under chcp 950): $dChcpFile"
Write-TLog "Required: dryrun | provider=discord | ✅ 完成｜Desktop | Big5 迴歸 discord 版"
Write-TLog "Actual new log lines:"
if ($newLinesDChcp.Count -eq 0) { Write-TLog "  (none)" } else { $newLinesDChcp | ForEach-Object { Write-TLog "  $_" } }
if ($failReasonsDChcp.Count -gt 0) { Write-TLog "Fail reasons: $($failReasonsDChcp -join ' ; ')" }
Write-TLog "VERDICT: $(if ($failReasonsDChcp.Count -eq 0) { 'PASS' } else { 'FAIL' })"
Write-TLog ""

# ---------------------------------------------------------------------------
# 清理：測試結束後清掉本 process 的測試用環境變數與暫存 quota 檔
foreach ($k in $AllEnvKeys) { [Environment]::SetEnvironmentVariable($k, $null, 'Process') }
Remove-Quota
foreach ($f in @('l1-for-chcp950.json', 'd-chcp950.json')) {
    $p = Join-Path $TestDir $f
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
}

$totalCases = $script:PassCount + $script:FailCount
Write-TLog "==== SUMMARY ===="
Write-TLog "PASS: $script:PassCount/$totalCases  FAIL: $script:FailCount"
if ($script:FailCount -gt 0) { Write-TLog "Failed cases: $($script:FailedCases -join ', ')" }
"PASS: $script:PassCount/$totalCases"
if ($script:FailCount -gt 0) { "FAIL: $script:FailCount  ($($script:FailedCases -join ', '))" }
