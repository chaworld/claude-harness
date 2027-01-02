# 排程入口:每週一 08:30 由工作排程器 ClaudeHealthCheck 呼叫。只量測與推播,不修改任何設定。
$ErrorActionPreference = 'Stop'
$py = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$log = 'C:\Users\USER\.claude\docs\metrics\health\run.log'
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
try {
    $out = & $py -X utf8 'C:\Users\USER\.claude\scripts\health\health_check.py' @args 2>&1
    Add-Content $log "$(Get-Date -Format s) OK $($out -join ' | ')"
    # 改動卡回查附在健檢報告最後;失敗只記 log,不影響健檢
    $report = $out | Where-Object { "$_" -like '*.md' } | Select-Object -First 1
    if ($report -and (Test-Path -LiteralPath "$report")) {
        $retro = & $py -X utf8 'C:\Users\USER\.claude\scripts\health\retro.py' due --report "$report" 2>&1
        if ($LASTEXITCODE -ne 0) { Add-Content $log "$(Get-Date -Format s) FAIL retro $($retro -join ' | ')" }
    }
} catch {
    Add-Content $log "$(Get-Date -Format s) FAIL $_"
    exit 1
}
