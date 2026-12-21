# 排程入口:每週一 08:30 由工作排程器 ClaudeHealthCheck 呼叫。只量測與推播,不修改任何設定。
$ErrorActionPreference = 'Stop'
$py = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$log = 'C:\Users\USER\.claude\docs\metrics\health\run.log'
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
try {
    $out = & $py -X utf8 'C:\Users\USER\.claude\scripts\health\health_check.py' @args 2>&1
    Add-Content $log "$(Get-Date -Format s) OK $($out -join ' | ')"
} catch {
    Add-Content $log "$(Get-Date -Format s) FAIL $_"
    exit 1
}
