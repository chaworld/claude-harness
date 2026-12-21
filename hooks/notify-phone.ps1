# notify-phone.ps1 (v3)
# Claude Code 多事件 hook：Stop / StopFailure / SubagentStop / Notification 共用同一支腳本，
# 依 hook_event_name 分流，用「標記行」（〔LINE〕或〔推播〕）驅動要不要推播到手機。
# v3：推播後端改為 Discord webhook（NOTIFY_PROVIDER 未設時的預設值）；LINE 保留但列為
# 廢棄路徑，設 NOTIFY_PROVIDER=line 即可切回。月額度機制只對 LINE 生效，Discord 無配額限制。
# 設計原則：任何錯誤都不得中斷 Claude 主流程 — 全程 try/catch，最終一律 exit 0。

$ErrorActionPreference = 'Stop'

$HookDir          = 'C:\Users\USER\.claude\hooks'
$LogFile          = Join-Path $HookDir 'notify-phone.log'
$DefaultQuotaFile = Join-Path $HookDir 'line-quota.json'

function Write-NotifyLog {
    param(
        [string]$Decision,
        [string]$EventName = '',
        [string]$Extra = ''
    )
    try {
        $ts = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
        $parts = @($Decision)
        if (-not [string]::IsNullOrEmpty($EventName)) { $parts += "event=$EventName" }
        if (-not [string]::IsNullOrEmpty($Extra)) { $parts += $Extra }
        $line = "$ts | " + ($parts -join ' | ')
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    } catch {
        # log 失敗也不得影響主流程
    }
}

function Get-EnvValue {
    param([string]$Name)
    $v = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ([string]::IsNullOrEmpty($v)) {
        $v = [Environment]::GetEnvironmentVariable($Name, 'User')
    }
    return $v
}

# v3：新／舊環境變數名並存。新名稱優先，讀不到才 fallback 舊 LINE_* 名稱。
function Get-NotifyEnvValue {
    param([string]$PrimaryName, [string]$FallbackName)
    $v = Get-EnvValue -Name $PrimaryName
    if ([string]::IsNullOrEmpty($v) -and -not [string]::IsNullOrEmpty($FallbackName)) {
        $v = Get-EnvValue -Name $FallbackName
    }
    return $v
}

function Get-JsonProperty {
    param($Obj, [string]$Name)
    if ($null -eq $Obj) { return $null }
    if ($Obj.PSObject.Properties.Name -contains $Name) {
        return $Obj.$Name
    }
    return $null
}

function Get-FirstJsonField {
    param($Obj, [string[]]$Names)
    foreach ($n in $Names) {
        $v = Get-JsonProperty -Obj $Obj -Name $n
        if (-not [string]::IsNullOrEmpty($v)) { return $v }
    }
    return $null
}

# 由後往前找第一個 〔LINE〕/[LINE]/〔推播〕/[推播] 標記行，回傳標記後的內容（含 emoji）。找不到回 $null。
# v3：新增 〔推播〕/[推播] 前綴，與 〔LINE〕/[LINE] 完全等效。
function Find-MarkerLine {
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return $null }
    $lines = $Text -split "`r`n|`n|`r"
    for ($i = $lines.Length - 1; $i -ge 0; $i--) {
        if ($lines[$i] -match '^\s*(?:〔LINE〕|\[LINE\]|〔推播〕|\[推播\])\s*(.+)$') {
            return $Matches[1]
        }
    }
    return $null
}

# 用 regex 交替匹配開頭 emoji（不可用字元索引，💬 是 surrogate pair）。
# v3：加 Color（Discord embed 顏色，十進位整數）。
function Get-MarkerCategory {
    param([string]$Content)
    if ($Content -match '^\s*(✅|💬|❌|⏳)') {
        $emoji = $Matches[1]
        switch ($emoji) {
            '✅' { return @{ Emoji = '✅'; Title = '✅ 完成'; Color = 3066993 } }
            '💬' { return @{ Emoji = '💬'; Title = '💬 等你決定'; Color = 15844367 } }
            '❌' { return @{ Emoji = '❌'; Title = '❌ 卡關'; Color = 15158332 } }
            '⏳' { return @{ Emoji = '⏳'; Title = '⏳ 進行中'; Color = 9807270 } }
        }
    }
    return @{ Emoji = ''; Title = 'ℹ️ 通知'; Color = 9807270 }
}

# 清洗摘要文字：去除 **、`，markdown 連結只留文字，空白收斂成單一空格，截斷。
function Clean-SummaryText {
    param([string]$Text, [int]$MaxLen = 60)
    if ([string]::IsNullOrEmpty($Text)) { return '' }
    $t = $Text
    $t = [regex]::Replace($t, '\[([^\]]*)\]\([^\)]*\)', '$1')
    $t = $t -replace '\*\*', ''
    $t = $t -replace '`', ''
    $t = [regex]::Replace($t, '\s+', ' ').Trim()
    if ($t.Length -gt $MaxLen) { $t = $t.Substring(0, $MaxLen) }
    return $t
}

function Truncate-Text {
    param([string]$Text, [int]$MaxLen)
    if ([string]::IsNullOrEmpty($Text)) { return '' }
    if ($Text.Length -gt $MaxLen) { return $Text.Substring(0, $MaxLen) }
    return $Text
}

function Get-QuotaState {
    param([string]$Path)
    $currentMonth = (Get-Date).ToString('yyyy-MM')
    $quota = $null
    if (Test-Path -LiteralPath $Path) {
        try { $quota = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json } catch { $quota = $null }
    }
    if ($null -eq $quota -or $quota.month -ne $currentMonth) {
        $quota = [PSCustomObject]@{ month = $currentMonth; count = 0 }
    }
    return $quota
}

# ---- 各事件處理：回傳 @{ Push=bool; SkipReason=string; Title=string; Body=string } ----

function Process-StopEvent {
    param($HookData)
    $lastMsg = Get-JsonProperty -Obj $HookData -Name 'last_assistant_message'
    $marker = Find-MarkerLine -Text $lastMsg
    if ($null -eq $marker) {
        return @{ Push = $false; SkipReason = 'no_marker' }
    }
    $cat = Get-MarkerCategory -Content $marker
    if ($cat.Emoji -eq '⏳') {
        $pushProgress = Get-NotifyEnvValue -PrimaryName 'NOTIFY_PUSH_PROGRESS' -FallbackName 'LINE_NOTIFY_PUSH_PROGRESS'
        if ($pushProgress -ne '1') {
            return @{ Push = $false; SkipReason = 'progress_tier' }
        }
    }
    $body = $marker -replace '^\s*(✅|💬|❌|⏳)\s*', ''
    $body = Clean-SummaryText -Text $body -MaxLen 60
    return @{ Push = $true; Title = $cat.Title; Body = $body; Color = $cat.Color }
}

function Process-NotificationEvent {
    param($HookData)
    $ntype = Get-JsonProperty -Obj $HookData -Name 'notification_type'
    $msg = Get-JsonProperty -Obj $HookData -Name 'message'
    if ($ntype -eq 'permission_prompt') {
        $body = if ([string]::IsNullOrEmpty($msg)) { '權限請求，等你批准' } else { Truncate-Text -Text $msg -MaxLen 120 }
        return @{ Push = $true; Title = '🔐 需要確認'; Body = $body; Color = 3447003 }
    } else {
        # idle_prompt 與其他未知 notification_type 一律不推播，落入 skip: notification_type。
        return @{ Push = $false; SkipReason = 'notification_type' }
    }
}

function Process-SubagentStopEvent {
    param($HookData)
    $agentType = Get-JsonProperty -Obj $HookData -Name 'agent_type'
    if ([string]::IsNullOrEmpty($agentType)) { $agentType = '' }
    # 預設不推播任何 subagent；要開回來設 NOTIFY_SUBAGENT_WHITELIST（逗號分隔 agent_type，如 verifier）。
    # v3：新名稱 NOTIFY_SUBAGENT_WHITELIST 優先，讀不到 fallback 舊 LINE_SUBAGENT_WHITELIST。
    $whitelistRaw = Get-NotifyEnvValue -PrimaryName 'NOTIFY_SUBAGENT_WHITELIST' -FallbackName 'LINE_SUBAGENT_WHITELIST'
    $whitelist = @($whitelistRaw -split ',' | ForEach-Object { $_.Trim().ToLowerInvariant() } | Where-Object { $_ -ne '' })
    if ($whitelist -notcontains $agentType.ToLowerInvariant()) {
        return @{ Push = $false; SkipReason = 'subagent_type' }
    }
    $body = "$agentType 已回報"
    $lastMsg = Get-JsonProperty -Obj $HookData -Name 'last_assistant_message'
    if (-not [string]::IsNullOrEmpty($lastMsg)) {
        $cleaned = Clean-SummaryText -Text $lastMsg -MaxLen 60
        if (-not [string]::IsNullOrEmpty($cleaned)) {
            $body = "$body`n$cleaned"
        }
    }
    return @{ Push = $true; Title = '🤖 Subagent 完成'; Body = $body; Color = 10181046 }
}

function Process-StopFailureEvent {
    param($HookData)
    $body = '回合異常結束，請回來查看'
    $msg = Get-FirstJsonField -Obj $HookData -Names @('message', 'reason', 'error', 'error_message', 'last_assistant_message')
    if (-not [string]::IsNullOrEmpty($msg)) {
        $cleaned = Truncate-Text -Text $msg -MaxLen 120
        $body = "$body`n$cleaned"
    }
    return @{ Push = $true; Title = '❌ 異常終止'; Body = $body; Color = 15158332 }
}

try {
    $eventName = ''

    # 1. 讀 stdin 全文並 parse JSON
    # 明確用 UTF-8 讀 stdin：不可依賴 [Console]::In（沿用 console codepage，
    # 本機預設 Big5 會把 UTF-8 中文 JSON 誤解碼、破壞結構）。
    # 也不要設定 [Console]::InputEncoding（stdin 重導向時可能拋 IOException）。
    $raw = (New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [System.Text.Encoding]::UTF8)).ReadToEnd()
    $hookData = $null
    try {
        $hookData = $raw | ConvertFrom-Json
    } catch {
        Write-NotifyLog "error: stdin JSON parse failed"
        exit 0
    }

    if ($null -eq $hookData) {
        Write-NotifyLog "error: stdin JSON parsed to null"
        exit 0
    }

    $eventName = Get-JsonProperty -Obj $hookData -Name 'hook_event_name'
    if ([string]::IsNullOrEmpty($eventName)) { $eventName = 'Stop' }

    # 2. provider 路由：NOTIFY_PROVIDER=discord|line（不分大小寫），未設 = discord（預設）。
    $providerRaw = Get-EnvValue -Name 'NOTIFY_PROVIDER'
    $provider = if ([string]::IsNullOrEmpty($providerRaw)) { 'discord' } else { $providerRaw.ToLowerInvariant() }
    if ($provider -ne 'discord' -and $provider -ne 'line') {
        Write-NotifyLog -Decision "error: unknown provider=$providerRaw" -EventName $eventName
        exit 0
    }

    # 3. 憑證讀取（process env 優先，fallback User-level 登錄檔）— provider-aware。
    $webhookUrl = $null
    $token  = $null
    $userId = $null
    if ($provider -eq 'discord') {
        $webhookUrl = Get-EnvValue -Name 'DISCORD_WEBHOOK_URL'
        if ([string]::IsNullOrEmpty($webhookUrl)) {
            Write-NotifyLog -Decision "error: missing credentials (discord webhook)" -EventName $eventName -Extra "provider=discord"
            exit 0
        }
    } else {
        $token  = Get-EnvValue -Name 'LINE_CHANNEL_TOKEN'
        $userId = Get-EnvValue -Name 'LINE_USER_ID'
        if ([string]::IsNullOrEmpty($token) -or [string]::IsNullOrEmpty($userId)) {
            Write-NotifyLog -Decision "error: missing credentials (token or userId)" -EventName $eventName -Extra "provider=line"
            exit 0
        }
    }

    # 4a. 總開關（新名稱 NOTIFY_ENABLED 優先，fallback 舊 LINE_NOTIFY_ENABLED）
    $enabledRaw = Get-NotifyEnvValue -PrimaryName 'NOTIFY_ENABLED' -FallbackName 'LINE_NOTIFY_ENABLED'
    if ($enabledRaw -eq '0') {
        Write-NotifyLog -Decision "skip: disabled" -EventName $eventName -Extra "provider=$provider"
        exit 0
    }

    # 4b. 依事件分流
    $result = switch ($eventName) {
        'Notification'  { Process-NotificationEvent -HookData $hookData }
        'SubagentStop'  { Process-SubagentStopEvent -HookData $hookData }
        'StopFailure'   { Process-StopFailureEvent -HookData $hookData }
        default         { Process-StopEvent -HookData $hookData }
    }

    if (-not $result.Push) {
        Write-NotifyLog -Decision "skip: $($result.SkipReason)" -EventName $eventName -Extra "provider=$provider"
        exit 0
    }

    # 4c. 月額度：只有 LINE 免費額度才有月上限，Discord webhook 沒有配額限制。
    $quota = $null
    $QuotaFile = $null
    $monthlyLimit = 180
    $prospectiveCount = 0
    if ($provider -eq 'line') {
        $quotaFileOverride = Get-EnvValue -Name 'LINE_QUOTA_FILE'
        $QuotaFile = if ([string]::IsNullOrEmpty($quotaFileOverride)) { $DefaultQuotaFile } else { $quotaFileOverride }

        $limitRaw = Get-EnvValue -Name 'LINE_MONTHLY_LIMIT'
        if (-not [string]::IsNullOrEmpty($limitRaw)) {
            $parsedLimit = 0
            if ([int]::TryParse($limitRaw, [ref]$parsedLimit)) { $monthlyLimit = $parsedLimit }
        }

        $quota = Get-QuotaState -Path $QuotaFile

        if ($quota.count -ge $monthlyLimit) {
            Write-NotifyLog -Decision "skip: quota" -EventName $eventName -Extra "provider=line"
            exit 0
        }

        $prospectiveCount = [int]$quota.count + 1
    }

    # 5. 組訊息
    $cwdVal = Get-JsonProperty -Obj $hookData -Name 'cwd'
    $cwdLeaf = 'Claude Code'
    if (-not [string]::IsNullOrEmpty($cwdVal)) {
        $leaf = Split-Path -Path $cwdVal -Leaf
        if (-not [string]::IsNullOrEmpty($leaf)) { $cwdLeaf = $leaf }
    }

    $messageText = "$($result.Title)｜$cwdLeaf`n$($result.Body)"

    # 額度尾註：(count+1) >= ceil(limit*0.8) 時追加。僅 LINE 生效。
    if ($provider -eq 'line') {
        $warnThreshold = [Math]::Ceiling($monthlyLimit * 0.8)
        if ($prospectiveCount -ge $warnThreshold) {
            $messageText += "（本月 $prospectiveCount/$monthlyLimit）"
        }
    }

    # 6. DRYRUN 或真送（新名稱 NOTIFY_DRYRUN 優先，fallback 舊 LINE_NOTIFY_DRYRUN）
    $dryRun = Get-NotifyEnvValue -PrimaryName 'NOTIFY_DRYRUN' -FallbackName 'LINE_NOTIFY_DRYRUN'
    if ($dryRun -eq '1') {
        $oneLine = ($messageText -replace "`r`n|`n|`r", ' ')
        $oneLine = Truncate-Text -Text $oneLine -MaxLen 100
        Write-NotifyLog -Decision "dryrun" -EventName $eventName -Extra "provider=$provider color=$($result.Color) $oneLine"
        exit 0
    }

    if ($provider -eq 'discord') {
        # Discord webhook：單一 embed。title 含狀態字，description 放清洗過的概要，
        # color 依狀態上色，footer 蓋上送出時間。成功回 HTTP 204 無內容，非失敗。
        $footerTs = (Get-Date).ToString('yyyy-MM-dd HH:mm')
        $embedTitle = "$($result.Title) ｜ $cwdLeaf"
        $payload = @{
            embeds = @(@{
                title       = $embedTitle
                description = $result.Body
                color       = $result.Color
                footer      = @{ text = $footerTs }
            })
        }
        $jsonBody = $payload | ConvertTo-Json -Depth 6
        $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($jsonBody)

        try {
            $resp = Invoke-WebRequest -Uri $webhookUrl -Method Post `
                -ContentType 'application/json; charset=utf-8' -Body $bodyBytes `
                -TimeoutSec 10 -UseBasicParsing

            $statusCode = [int]$resp.StatusCode
            Write-NotifyLog -Decision "send" -EventName $eventName -Extra "provider=discord http=$statusCode"
        } catch {
            $statusCode = ''
            try {
                if ($_.Exception.Response) {
                    $statusCode = [int]$_.Exception.Response.StatusCode
                }
            } catch {}
            if ($statusCode -eq '') { $statusCode = 'unknown' }
            Write-NotifyLog -Decision "error: send failed" -EventName $eventName -Extra "provider=discord http=$statusCode"
        }
    } else {
        $endpoint = 'https://api.line.me/v2/bot/message/push'
        $payload = @{
            to       = $userId
            messages = @(@{ type = 'text'; text = $messageText })
        }
        $jsonBody = $payload | ConvertTo-Json -Depth 5
        $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($jsonBody)

        try {
            $headers = @{ Authorization = "Bearer $token" }
            Invoke-RestMethod -Uri $endpoint -Method Post -Headers $headers `
                -ContentType 'application/json; charset=utf-8' -Body $bodyBytes `
                -TimeoutSec 10 | Out-Null

            # HTTP 成功才把計數檔 count +1
            $quota.count = $prospectiveCount
            ($quota | ConvertTo-Json) | Set-Content -LiteralPath $QuotaFile -Encoding UTF8

            Write-NotifyLog -Decision "send" -EventName $eventName -Extra "provider=line http=200"
        } catch {
            $statusCode = ''
            try {
                if ($_.Exception.Response) {
                    $statusCode = [int]$_.Exception.Response.StatusCode
                }
            } catch {}
            if ($statusCode -eq '') { $statusCode = 'unknown' }
            Write-NotifyLog -Decision "error: send failed" -EventName $eventName -Extra "provider=line http=$statusCode"
        }
    }

    exit 0
} catch {
    try {
        $summary = $_.Exception.Message
        if ($summary.Length -gt 200) { $summary = $summary.Substring(0, 200) }
        Write-NotifyLog -Decision "error: $summary" -EventName $eventName
    } catch {}
    exit 0
}
