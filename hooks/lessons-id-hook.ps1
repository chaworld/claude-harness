# lessons-id-hook.ps1 — PostToolUse hook(Edit|Write|Bash|PowerShell)【已於 2026-11-02 經 user 授權部署;掛載於 settings.json 的 hooks.PostToolUse(Edit、Write、Bash、PowerShell 各一組,以 if 過濾 41-lessons.md)】
# 剛動過 41-lessons.md 的那一次工具呼叫之後,跑 check-lessons-ids.ps1;有「新」違規就 exit 2,
# 把違規清單寫進 stderr,讓模型在同一回合自己修(只准改自己剛追加的條目)。
# 其餘一律 exit 0(fail-open):沒碰 41-lessons.md、stdin 讀不到或不是 JSON、檢查腳本自己出錯(exit 2 以外)。
# stdin 一律用 UTF-8 StreamReader 讀(41-lessons L110:[Console]::In 會讓中文 JSON 解析失敗);stderr 寫 UTF-8 位元組。
param(
  [string]$Checker = (Join-Path $PSScriptRoot '..\scripts\check-lessons-ids.ps1'),
  [string]$Baseline = (Join-Path $PSScriptRoot 'lessons-ids.baseline'),
  [string]$Lessons = '',   # 測試用:覆寫檢查對象;正式掛載時不帶
  [string]$Archive = ''
)

function Write-HookError([string]$Message) {
  $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($Message + "`n")
  $stream = [Console]::OpenStandardError()
  $stream.Write($bytes, 0, $bytes.Length)
  $stream.Flush()
}

try {
  $reader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)
  $raw = $reader.ReadToEnd()
  if (-not $raw) { exit 0 }
  $payload = $raw | ConvertFrom-Json
  $toolInput = $payload.tool_input
  if ($null -eq $toolInput) { exit 0 }

  $target = ([string]$toolInput.file_path) + ' ' + ([string]$toolInput.command)
  if ($target -notmatch '41-lessons\.md') { exit 0 }   # 只有碰到 41-lessons.md 的呼叫才檢查(封存檔另有 -archive 後綴,一併涵蓋)

  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'pwsh'
  $checkerArgs = @('-NoProfile', '-File', $Checker)
  # 方案 A 清完舊帳後不會部署 Baseline;檔案不在就不帶 -Baseline(帶一個不存在的路徑,checker 會 exit 2,被這支當成放行)
  if ($Baseline -and (Test-Path -LiteralPath $Baseline)) { $checkerArgs += @('-Baseline', $Baseline) }
  foreach ($a in $checkerArgs) { [void]$psi.ArgumentList.Add($a) }
  if ($Lessons) { foreach ($a in @('-Lessons', $Lessons)) { [void]$psi.ArgumentList.Add($a) } }
  if ($Archive) { foreach ($a in @('-Archive', $Archive)) { [void]$psi.ArgumentList.Add($a) } }
  $psi.RedirectStandardOutput = $true
  $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  $proc = [System.Diagnostics.Process]::Start($psi)
  $out = $proc.StandardOutput.ReadToEnd()
  $proc.WaitForExit()

  if ($proc.ExitCode -eq 1) {
    $new = ($out -split "`r?`n" | Where-Object { $_ -like 'NEW *' }) -join "`n"
    Write-HookError ("lessons-id-check: 41-lessons.md 出現新的編號/結構違規:`n" + $new +
      "`n處理:只修你這回合剛追加的那條。重號 → 跑 check-lessons-ids.ps1 -Next 取新號,改你自己的標題(同號兩條中行號較大者才改);標題黏行 → 在 `## L` 前補換行;違規不是你追加的 → 不要動,回報 user。")
    exit 2
  }
  exit 0
} catch {
  exit 0
}
