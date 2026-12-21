# e2e_chcp950.ps1
# 驗收條 15：在 chcp 950（Big5）主控台下，用 System.Diagnostics.Process 把 UTF-8 bytes
# 直接灌進 agentlog.py 的子行程 stdin（不經 PowerShell pipeline 字串轉碼），驗證含中文
# cwd 路徑與中文 prompt 的 session 可以正確處理、輸出檔的中文與原文逐字一致。
#
# 隔離：全部狀態（state/vault/projects/假 repo）都在 $env:TEMP 底下的新資料夾，
# 絕不寫到真實的 state_dir（C:\Users\USER\AppData\Local\agentlog\state\）。R8（2026-09-26
# 第 2 次隔離修正）另外把這個資料夾設成子行程的 AGENTLOG_SANDBOX：就算路由邏輯本身算錯了
# cwd，agentlog.py 的寫入層也會直接拒絕沙箱之外的路徑，不會真的寫出去。結束時不論成功、
# 失敗或中途丟例外，都在 finally 清掉整個沙箱並還原主控台字碼頁。子行程另設
# PYTHONDONTWRITEBYTECODE=1，不在 hooks\agentlog 底下留 __pycache__（G4）。
#
# 用法：pwsh -NoProfile -File e2e_chcp950.ps1
# 結果：exit 0 代表全部通過；同時把結果寫進 tests\logs\chcp950-<時間戳>.log。

$ErrorActionPreference = 'Stop'

$AgentLogScript = 'C:\Users\USER\.claude\hooks\agentlog\agentlog.py'
$PythonExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$LogsDir = Join-Path $PSScriptRoot 'logs'
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$LogFile = Join-Path $LogsDir "chcp950-$timestamp.log"
$transcript_lines = @()

function Write-Log {
    param([string]$Line)
    Add-Content -LiteralPath $LogFile -Value $Line -Encoding UTF8
    Write-Host $Line
}

$overallOk = $true
# finally 要能安全判斷「沙箱建立了沒」與「主控台字碼頁要還原成什麼」，所以在 try 之前先給初值。
$sandboxRoot = $null
$originalCodepage = (cmd /c chcp) -replace '[^\d]', ''

try {
    # 切到 Big5 主控台，重現這台機器的真實環境（L20 已知坑）。
    # 注意：pwsh 7 的 [Console]::OutputEncoding 會固定回報 65001（UTF-8），與真正的
    # OS 主控台字碼頁是兩回事；要看「chcp 950 有沒有真的生效」得另外問 cmd /c chcp。
    chcp 950 | Out-Null
    $realCodepage = (cmd /c chcp) -replace '[^\d]', ''
    Write-Log "chcp950 e2e 測試開始：$timestamp"
    Write-Log "OS 主控台實際字碼頁（cmd /c chcp）：$realCodepage"
    if ($realCodepage -ne '950') {
        Write-Log "WARNING：chcp 950 似乎沒有生效，實際字碼頁是 $realCodepage（測試仍會用位元組層級寫入 stdin，結果不受影響）"
    }

    $sandboxRoot = Join-Path $env:TEMP ("agentlog-chcp950-" + [System.Guid]::NewGuid().ToString('N'))
    $stateDir = Join-Path $sandboxRoot 'state'
    $vaultRoot = Join-Path $sandboxRoot 'vault_root'
    $vaultCopyDir = Join-Path $vaultRoot '30-39 Resources\Claude Memory\agent-logs'
    $projectsDir = Join-Path $sandboxRoot 'projects'
    $repoDir = Join-Path $sandboxRoot '中文資料夾-測試'
    $gitDir = Join-Path $repoDir '.git'

    foreach ($d in @($stateDir, $vaultRoot, $vaultCopyDir, $projectsDir, $repoDir, $gitDir)) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }
    # R7（2026-09-26 第 2 次隔離修正）：.git 資料夾要有 HEAD 才算「有效」的 repo 標記。
    Set-Content -LiteralPath (Join-Path $gitDir 'HEAD') -Value 'ref: refs/heads/main' -Encoding UTF8 -NoNewline

    $configPath = Join-Path $sandboxRoot 'agentlog.json'
    $configObj = [ordered]@{
        author        = 'onedream'
        vault_copy_dir = $vaultCopyDir
        vault_root     = $vaultRoot
        state_dir      = $stateDir
        projects_dir   = $projectsDir
        public_repo_guard = $false
    }
    ($configObj | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $configPath -Encoding UTF8

    $chineseText = '測試中文編碼在 chcp 950 主控台下是否正常：繁體中文、標點符號「」、emoji 皆需逐字保留。'
    $sessionId = [System.Guid]::NewGuid().ToString()

    $transcriptPath = Join-Path $sandboxRoot 'transcript.jsonl'
    $userLine = @{
        type      = 'user'
        timestamp = '2026-09-26T06:00:00.000Z'
        isSidechain = $false
        message   = @{ role = 'user'; content = $chineseText }
        origin    = @{ kind = 'human' }
    } | ConvertTo-Json -Compress -Depth 6
    [System.IO.File]::WriteAllText($transcriptPath, $userLine + "`n", (New-Object System.Text.UTF8Encoding($false)))

    $stdinObj = @{
        session_id      = $sessionId
        transcript_path  = $transcriptPath
        cwd              = $repoDir
    } | ConvertTo-Json -Compress -Depth 4
    $stdinBytes = [System.Text.Encoding]::UTF8.GetBytes($stdinObj)

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $PythonExe
    $psi.Arguments = "-X utf8 `"$AgentLogScript`" --event stop --config `"$configPath`""
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    # R8：寫入層沙箱——就算路由邏輯算錯 cwd，子行程也絕對寫不出 $sandboxRoot。
    $psi.EnvironmentVariables['AGENTLOG_SANDBOX'] = $sandboxRoot
    # G4：hooks\agentlog 可能整個被收進 .claude 的 git，子行程不得寫 bytecode。
    $psi.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
    # 測試不准連網（公開 repo 防護的網路函式在這個變數存在時不建立任何連線）。
    $psi.EnvironmentVariables['AGENTLOG_NO_NETWORK'] = '1'

    $proc = [System.Diagnostics.Process]::Start($psi)
    $proc.StandardInput.BaseStream.Write($stdinBytes, 0, $stdinBytes.Length)
    $proc.StandardInput.BaseStream.Close()
    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()

    Write-Log "子行程 exit code：$($proc.ExitCode)"
    if ($stdout) { Write-Log "stdout: $stdout" }
    if ($stderr) { Write-Log "stderr: $stderr" }

    if ($proc.ExitCode -ne 0) {
        $overallOk = $false
        Write-Log "FAIL：agentlog.py exit code 不是 0"
    }

    $producedFiles = Get-ChildItem -LiteralPath $repoDir -Recurse -Filter '*.md' -ErrorAction SilentlyContinue
    if (-not $producedFiles -or $producedFiles.Count -eq 0) {
        $overallOk = $false
        Write-Log "FAIL：假 repo 底下沒有產生任何 .md 正本"
    } else {
        $docText = Get-Content -LiteralPath $producedFiles[0].FullName -Raw -Encoding UTF8
        if ($docText.Contains($chineseText)) {
            Write-Log "PASS：輸出檔的中文與夾具原文逐字一致"
        } else {
            $overallOk = $false
            Write-Log "FAIL：輸出檔內容與原文不一致（可能亂碼）"
            Write-Log "---- 實際內容片段 ----"
            Write-Log ($docText.Substring(0, [Math]::Min(400, $docText.Length)))
        }
        if ($producedFiles[0].DirectoryName -like "*中文資料夾-測試*") {
            Write-Log "PASS：中文 cwd 路徑本身也正確保留（正本落在含中文的資料夾底下）"
        } else {
            $overallOk = $false
            Write-Log "FAIL：正本沒有落在預期的中文資料夾底下：$($producedFiles[0].DirectoryName)"
        }
    }
}
catch {
    $overallOk = $false
    Write-Log "EXCEPTION：$($_.Exception.Message)"
}
finally {
    # F7（2026-09-26 第 3 輪修正）：沙箱與暫存清理一定放在 finally——try 中途丟例外時也不能
    # 把沙箱留在 %TEMP%；清完再確認一次，清不乾淨就算失敗。最後還原主控台字碼頁，避免
    # chcp 950 影響到呼叫這支腳本的主控台。
    if ($sandboxRoot -and (Test-Path -LiteralPath $sandboxRoot)) {
        Remove-Item -LiteralPath $sandboxRoot -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $sandboxRoot) {
            $overallOk = $false
            Write-Log "FAIL：沙箱清不乾淨：$sandboxRoot"
        } else {
            Write-Log "沙箱已清除：$sandboxRoot"
        }
    }
    if ($originalCodepage) {
        chcp $originalCodepage | Out-Null
    }
}

if ($overallOk) {
    Write-Log "==== 總結：PASS ===="
    Write-Host "log 已寫入：$LogFile"
    exit 0
} else {
    Write-Log "==== 總結：FAIL ===="
    Write-Host "log 已寫入：$LogFile"
    exit 1
}
