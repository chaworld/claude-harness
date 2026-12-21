# hook-health-check.ps1 -- SessionStart hook:檢查 settings.json 每個 command hook 指到的執行檔與腳本是否存在。
# 為什麼要有:hook 的 command 寫的是直譯器的絕對路徑(例如 Python312\python.exe)。直譯器被升級或移除後,
#   Claude Code 把「hook 啟動不了」當成非阻斷錯誤,工具照常執行,guard 等於失效而且不容易察覺。
# 為什麼用 pwsh 寫:這支要檢查 python 在不在,所以不能靠 python 執行。
# 行為:
#   全部存在 -> 不輸出任何東西,exit 0。
#   有缺 -> stdout 輸出一段 JSON:systemMessage(給使用者看的警告)與
#           hookSpecificOutput.additionalContext(進模型 context,要求模型在第一則回覆轉告使用者),exit 0。
#   任何例外 -> exit 0、不輸出(fail-open,不影響 session 啟動)。
# 檢查範圍:hooks 區段裡 type 為 command 的每個 hook。
#   command 是絕對路徑 -> 檔案要存在;不是絕對路徑(例如 pwsh)-> 要能在 PATH 找到。
#   args 裡以 .py 或 .ps1 結尾的絕對路徑 -> 檔案要存在。
param(
  [string]$SettingsPath = 'C:\Users\USER\.claude\settings.json'
)

function Get-CommandHooks($Node) {
  if ($null -eq $Node -or $Node -is [string] -or $Node -is [ValueType]) { return }
  if ($Node -is [pscustomobject]) {
    if ($Node.PSObject.Properties['command'] -and $Node.command -is [string]) { $Node }
    foreach ($prop in $Node.PSObject.Properties) { Get-CommandHooks $prop.Value }
    return
  }
  if ($Node -is [System.Collections.IEnumerable]) { foreach ($item in $Node) { Get-CommandHooks $item } }
}

try {
  # stdin 的事件內容用不到,但要讀完,避免上游寫入時卡住。
  $reader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)
  $null = $reader.ReadToEnd()

  $settings = Get-Content -LiteralPath $SettingsPath -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
  $missing = New-Object System.Collections.Generic.List[string]
  foreach ($hook in @(Get-CommandHooks $settings.hooks)) {
    $command = [string]$hook.command
    if ($command -match '^[A-Za-z]:[\\/]') {
      if (-not (Test-Path -LiteralPath $command -PathType Leaf)) { $missing.Add("執行檔不存在:$command") }
    } elseif ($command -and -not (Get-Command -Name $command -CommandType Application -ErrorAction SilentlyContinue)) {
      $missing.Add("PATH 找不到指令:$command")
    }
    foreach ($arg in @($hook.args)) {
      if ($arg -is [string] -and $arg -match '^[A-Za-z]:[\\/].+\.(py|ps1)$' -and -not (Test-Path -LiteralPath $arg -PathType Leaf)) {
        $missing.Add("腳本不存在:$arg")
      }
    }
  }
  $unique = @($missing | Sort-Object -Unique)
  if ($unique.Count -eq 0) { exit 0 }

  $list = ($unique | ForEach-Object { '  - ' + $_ }) -join "`n"
  $warning = "hook 健檢:settings.json 有 $($unique.Count) 個 hook 指到不存在的檔案,這些 hook 現在不會執行,對應的 guard 已經失效。`n$list`n處理:裝回缺少的直譯器或腳本,或把 $SettingsPath 裡的路徑改成現有的位置。"
  $output = [ordered]@{
    systemMessage      = $warning
    hookSpecificOutput = [ordered]@{
      hookEventName     = 'SessionStart'
      additionalContext = $warning + "`n請在這個 session 的第一則回覆開頭,把上面這段警告原樣轉告使用者。"
    }
  }
  $json = $output | ConvertTo-Json -Depth 4 -Compress
  $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($json + "`n")
  $stdout = [Console]::OpenStandardOutput()
  $stdout.Write($bytes, 0, $bytes.Length)
  $stdout.Flush()
  exit 0
} catch {
  exit 0
}
