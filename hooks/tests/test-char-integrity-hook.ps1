# test-char-integrity-hook.ps1 -- ..\char_integrity_hook.py 的測試
# 用法:pwsh -NoProfile -File test-char-integrity-hook.ps1
# 全綠 exit 0、有 FAIL exit 1。只用系統暫存目錄的隨機子目錄(結束刪除);斷言只比對 ASCII(L 編號、exit code)。
# -HookPath:受測腳本;預設 ..\char_integrity_hook.py(用 python 執行)
param([string]$HookPath = '')
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)   # 測試名稱含中文;不依賴主控台碼頁(cp950,見 41-lessons L173)
if (-not $HookPath) { $HookPath = Join-Path $PSScriptRoot '..\char_integrity_hook.py' }
$hook = (Resolve-Path $HookPath).Path
$pyExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('char-integrity-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0

function Write-FixtureBytes([string]$Name, [byte[]]$Bytes) {
  $p = Join-Path $tmp $Name
  [IO.File]::WriteAllBytes($p, $Bytes)
  return $p
}
function Write-FixtureText([string]$Name, [string]$Text) { return (Write-FixtureBytes $Name $utf8.GetBytes($Text)) }

function Invoke-Hook([string]$StdinText) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $pyExe; $launchArgs = @('-X', 'utf8', $hook)
  foreach ($a in $launchArgs) { [void]$psi.ArgumentList.Add($a) }
  $psi.RedirectStandardInput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardOutput = $true
  $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
  $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  $proc = [System.Diagnostics.Process]::Start($psi)
  $bytes = $utf8.GetBytes($StdinText)
  $proc.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $proc.StandardInput.Close()
  $err = $proc.StandardError.ReadToEnd(); [void]$proc.StandardOutput.ReadToEnd(); $proc.WaitForExit()
  return [pscustomobject]@{ Code = $proc.ExitCode; Err = $err }
}
function New-Payload([string]$Tool, [hashtable]$ToolInput) {
  return (@{ tool_name = $Tool; tool_input = $ToolInput; cwd = $tmp } | ConvertTo-Json -Depth 6 -Compress)
}
function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}
# 反例:exit 2 且 stderr 含指定 L 編號;正例:exit 0 且 stderr 為空
function Assert-Caught([string]$Name, [string]$Json, [string]$LTag) {
  $r = Invoke-Hook $Json
  Assert-That ($Name + ' [caught]') ($r.Code -eq 2 -and $r.Err -match [regex]::Escape($LTag)) ('code=' + $r.Code + ' err=' + $r.Err)
}
function Assert-Clean([string]$Name, [string]$Json) {
  $r = Invoke-Hook $Json
  Assert-That ($Name + ' [clean]') ($r.Code -eq 0 -and -not $r.Err) ('code=' + $r.Code + ' err=' + $r.Err)
}

try {
  $cjk = -join ([char]0x4E2D, [char]0x6587)   # 「中文」
  # ---- 檔案面 ----
  $mixed = Write-FixtureText 'mixed.txt' ("line1`r`nline2`nline3`r`n")
  $lfOnly = Write-FixtureText 'lf.txt' ("line1`nline2`nline3`n")
  $crlfOnly = Write-FixtureText 'crlf.txt' ("line1`r`nline2`r`n")
  Assert-Caught 'T01 L98 L178 Write 後行尾混雜' (New-Payload 'Write' @{ file_path = $mixed; content = "line1`r`nline2`nline3`r`n" }) 'L98'
  Assert-Clean 'T01 L98 L178 Write 純 LF' (New-Payload 'Write' @{ file_path = $lfOnly; content = 'line1' })
  Assert-Clean 'T01 L98 L178 Write 純 CRLF' (New-Payload 'Write' @{ file_path = $crlfOnly; content = 'line1' })

  $fffd = Write-FixtureText 'fffd.txt' ("abc " + [char]0xFFFD + " def`n")
  $bigBytes = New-Object System.Collections.Generic.List[byte]
  $bigBytes.AddRange([byte[]](0x61, 0x62, 0xA4, 0xA4, 0xE5, 0x20, 0x63, 0x0A))   # 孤立的高位元組:不是合法 UTF-8
  $badUtf8 = Write-FixtureBytes 'bad-utf8.txt' $bigBytes.ToArray()
  $goodCjk = Write-FixtureText 'good-cjk.txt' ($cjk + "`n")
  Assert-Caught 'T02 L149 L62 含 U+FFFD' (New-Payload 'Write' @{ file_path = $fffd; content = 'abc' }) 'L149'
  Assert-Caught 'T02 L62 非法 UTF-8(Big5 亂碼)' (New-Payload 'Write' @{ file_path = $badUtf8; content = 'ab' }) 'L62'
  Assert-Clean 'T02 L62 L149 合法中文' (New-Payload 'Write' @{ file_path = $goodCjk; content = $cjk })

  $ctrl = Write-FixtureText 'ctrl.env' ("FFMPEG_PATH=C:" + [char]8 + "wekyb3d8" + [char]12 + "fmpeg.exe`n")
  $okEnv = Write-FixtureText 'ok.env' "FFMPEG_PATH=C:/Users/x/ffmpeg.exe`n"
  Assert-Caught 'T03 L143 含控制字元(路徑被吃成亂碼)' (New-Payload 'Write' @{ file_path = $ctrl; content = 'FFMPEG_PATH=C:' }) 'L143'
  Assert-Clean 'T03 L143 路徑正常的 .env' (New-Payload 'Write' @{ file_path = $okEnv; content = 'FFMPEG_PATH=C:/Users' })

  # Edit 逐字落檔
  $editBad = Write-FixtureText 'edit-bs.py' ("p = 'C:Users" + "x'`n")      # 反斜線被吃掉
  $editOk = Write-FixtureText 'edit-ok.py' ("p = 'C:" + '\Users\x' + "'`n")
  $newStr = "p = 'C:" + '\Users\x' + "'"
  Assert-Caught 'T04 L93 L245 Edit 後反斜線被吃(new_string 不在檔案裡)' (New-Payload 'Edit' @{ file_path = $editBad; old_string = 'p'; new_string = $newStr }) 'L93'
  Assert-Clean 'T04 L93 L245 Edit 逐字落檔' (New-Payload 'Edit' @{ file_path = $editOk; old_string = 'p'; new_string = $newStr })
  $trail = Write-FixtureText 'edit-trail.ps1' ("Pattern =`nnext`n")
  Assert-Caught 'T05 L106 Edit 結尾空白被吃掉' (New-Payload 'Edit' @{ file_path = $trail; old_string = 'R ='; new_string = 'Pattern = ' }) 'L106'
  $trailOk = Write-FixtureText 'edit-trail-ok.ps1' ("Pattern = 1`n")
  Assert-Clean 'T05 L106 Edit 結尾空白有保留(後接非空白)' (New-Payload 'Edit' @{ file_path = $trailOk; old_string = 'R'; new_string = 'Pattern = 1' })
  $crlfTarget = Write-FixtureText 'edit-crlf.txt' ("alpha`r`nbeta`r`n")
  Assert-Clean 'T05 L98 Edit 容許 CRLF/LF 差異' (New-Payload 'Edit' @{ file_path = $crlfTarget; old_string = 'x'; new_string = "alpha`nbeta" })
  $truncated = Write-FixtureText 'write-trunc.txt' "abc`n"
  Assert-Caught 'T05 L106 Write 內容沒有逐字落檔(被截斷)' (New-Payload 'Write' @{ file_path = $truncated; content = "abc`ndef`n" }) 'L106'

  # JS/TS 單反斜線路徑
  $jsBad = Write-FixtureText 'bad-path.ts' ("const p = 'C:" + '\Users\USER\.claude\hooks\n.ps1' + "';`n")
  $jsDouble = Write-FixtureText 'ok-double.ts' ("const p = 'C:" + '\\Users\\USER' + "';`n")
  $jsSlash = Write-FixtureText 'ok-slash.ts' "const p = 'C:/Users/USER/notify.ps1';`n"
  Assert-Caught 'T06 L93 TS 字串單反斜線 Windows 路徑' (New-Payload 'Write' @{ file_path = $jsBad; content = 'const p' }) 'L93'
  Assert-Clean 'T06 L93 TS 雙反斜線路徑' (New-Payload 'Write' @{ file_path = $jsDouble; content = 'const p' })
  Assert-Clean 'T06 L93 TS 正斜線路徑' (New-Payload 'Write' @{ file_path = $jsSlash; content = 'const p' })

  # 不可見/私用區字元(L149、L167)
  $pua = Write-FixtureText 'pua.py' ("MARK = '" + [char]0xE000 + "'`n")
  $plainPy = Write-FixtureText 'plain.py' "MARK = '\ue000'`n"
  Assert-Caught 'T07 L149 L167 py 檔含私用區真字元' (New-Payload 'Write' @{ file_path = $pua; content = 'MARK' }) 'L149'
  Assert-Clean 'T07 L149 L167 py 檔保留字面跳脫序列' (New-Payload 'Write' @{ file_path = $plainPy; content = 'MARK' })

  # 標準庫同名腳本(L79)
  $stdName = Write-FixtureText 'inspect.py' "x = 1`n"
  $probeName = Write-FixtureText '_probe_inspect.py' "x = 1`n"
  Assert-Caught 'T08 L79 腳本檔名 inspect.py 蓋標準庫' (New-Payload 'Write' @{ file_path = $stdName; content = 'x = 1' }) 'L79'
  Assert-Clean 'T08 L79 腳本檔名加前綴' (New-Payload 'Write' @{ file_path = $probeName; content = 'x = 1' })

  # ---- 指令面 ----
  $nl = "`n"
  $hdBs = (@('python - <<''EOF''', 'import re', 'pat = re.compile(r''\\h\b'')', 'EOF') -join $nl)
  $hdPlain = (@('python - <<''EOF''', 'print(1 + 1)', 'EOF') -join $nl)
  $hdStdout = (@('git commit -m "$(cat <<''EOF''', 'note C:\\temp and \n', 'EOF', ')"') -join $nl)
  # 2.1.340 起 Bash 工具照 Git Bash 規則傳指令:加引號的 heredoc 原樣保留,只有沒加引號的會被 bash 處理反斜線
  Assert-Clean 'T10 L117 加引號的 python heredoc 含雙反斜線' (New-Payload 'Bash' @{ command = $hdBs })
  Assert-Clean 'T10 L117 L199 python heredoc 無反斜線' (New-Payload 'Bash' @{ command = $hdPlain })
  Assert-Clean 'T10 L117 heredoc 只印到 stdout(不寫檔不執行)' (New-Payload 'Bash' @{ command = $hdStdout })
  $hdNl = (@('python - <<''PY''', 'text = text.replace(''a'', ''x\ny'')', 'PY') -join $nl)
  Assert-Clean 'T10 L217 加引號的 python heredoc 含 \n' (New-Payload 'Bash' @{ command = $hdNl })
  $hdBsBare = (@('python - <<EOF', 'import re', 'pat = re.compile(r''\\h\b'')', 'EOF') -join $nl)
  Assert-Caught 'T10 L117 沒加引號的 python heredoc 含雙反斜線' (New-Payload 'Bash' @{ command = $hdBsBare }) 'L117'
  $hdDollarBare = (@('python - <<EOF', 'print("cost \$5")', 'EOF') -join $nl)
  Assert-Clean 'T10 L117 沒加引號的 heredoc 用 \$ 刻意跳脫' (New-Payload 'Bash' @{ command = $hdDollarBare })
  $hdBsSlash = (@('python - <<\EOF', 'pat = r''C:\\x''', 'EOF') -join $nl)
  Assert-Clean 'T10 L117 反斜線定界符(<<\EOF)等同加引號' (New-Payload 'Bash' @{ command = $hdBsSlash })
  $hdNlBare = (@('python - <<PY', 'print(''x\ny'')', 'PY') -join $nl)
  Assert-Clean 'T10 L117 沒加引號但只有 \n(bash 不處理)' (New-Payload 'Bash' @{ command = $hdNlBare })
  $catTarget = $tmp.Replace('\', '/') + '/out.txt'
  $hdCat = (@(('cat > ' + $catTarget + ' <<''EOF'''), 'C:\\Users\\USER\\x', 'EOF') -join $nl)
  Assert-Clean 'T10 L79 加引號 cat 寫檔,但檔案不存在(沒執行)不比對' (New-Payload 'Bash' @{ command = $hdCat })
  [void](Write-FixtureText 'out.txt' "C:\\Users\\USER\\x`n")
  Assert-Clean 'T10 L245 加引號 cat 寫檔,內容相符' (New-Payload 'Bash' @{ command = $hdCat })
  [void](Write-FixtureText 'out.txt' "C:\Users\USER\x`n")
  Assert-Caught 'T10 L245 加引號 cat 寫檔,反斜線少了一半' (New-Payload 'Bash' @{ command = $hdCat }) 'L245'
  $hdCatLater = $hdCat + $nl + ('sed -i s/x/y/ ' + $catTarget)
  Assert-Clean 'T10 L245 寫完又被後面的指令改,不比對' (New-Payload 'Bash' @{ command = $hdCatLater })
  $hdCatBare = (@(('cat > ' + $catTarget + ' <<EOF'), 'C:\\Users\\USER\\x', 'EOF') -join $nl)
  Assert-Caught 'T10 L117 沒加引號的 cat 寫檔含雙反斜線' (New-Payload 'Bash' @{ command = $hdCatBare }) 'L117'
  $hdCatOk = (@(('cat > ' + $catTarget + ' <<''EOF'''), 'C:/Users/USER/x', 'EOF') -join $nl)
  [void](Write-FixtureText 'out.txt' "C:/Users/USER/x`n")
  Assert-Clean 'T10 L79 cat heredoc 寫檔用正斜線' (New-Payload 'Bash' @{ command = $hdCatOk })

  $printfBad = 'printf ''FFMPEG_PATH=C:\Users\x\ffmpeg.exe\n'' >> ' + $tmp.Replace('\', '/') + '/none.env'
  $printfOk = 'printf ''%s\n'' hello > ' + $tmp.Replace('\', '/') + '/none2.txt'
  Assert-Caught 'T11 L143 printf 寫檔含 Windows 路徑' (New-Payload 'Bash' @{ command = $printfBad }) 'L143'
  Assert-Clean 'T11 L143 printf 只用 \n 換行' (New-Payload 'Bash' @{ command = $printfOk })

  $bigBody = (1..120 | ForEach-Object { 'line ' + $_ }) -join $nl
  $bigHd = 'cat > ' + $tmp.Replace('\', '/') + '/big.md <<''EOF''' + $nl + $bigBody + $nl + 'EOF'
  $smallHd = 'cat > ' + $tmp.Replace('\', '/') + '/small.md <<''EOF''' + $nl + 'line 1' + $nl + 'EOF'
  Assert-Caught 'T12 L66 超過 100 行的 heredoc 寫檔' (New-Payload 'Bash' @{ command = $bigHd }) 'L66'
  Assert-Clean 'T12 L66 小 heredoc 寫檔' (New-Payload 'Bash' @{ command = $smallHd })

  $hdCjk = (@('python - <<''PY''', ('print("' + $cjk + '")'), 'PY') -join $nl)
  $hdCjkFlag = (@('python -X utf8 - <<''PY''', ('print("' + $cjk + '")'), 'PY') -join $nl)
  Assert-Caught 'T13 L62 python stdin heredoc 含中文' (New-Payload 'Bash' @{ command = $hdCjk }) 'L62'
  Assert-Clean 'T13 L62 python -X utf8 heredoc 含中文' (New-Payload 'Bash' @{ command = $hdCjkFlag })
  Assert-Caught 'T13 L62 python -I 含中文且無 -X utf8' (New-Payload 'Bash' @{ command = ('python -I -c "print(''' + $cjk + ''')"') }) 'L62'
  Assert-Clean 'T13 L62 python -X utf8 -I 含中文' (New-Payload 'Bash' @{ command = ('python -X utf8 -I -c "print(''' + $cjk + ''')"') })

  Assert-Caught 'T14 L92 L135 git commit -F - 後接 here-string' (New-Payload 'PowerShell' @{ command = "git commit -q -F - @'`nmsg`n'@" }) 'L135'
  Assert-Clean 'T14 L92 L135 here-string 走管線' (New-Payload 'PowerShell' @{ command = "@'`nmsg`n'@ | git commit -q -F -" })
  Assert-Clean 'T14 L135 git commit -F 檔案' (New-Payload 'PowerShell' @{ command = 'git commit -q -F C:/x/msg.txt' })

  Assert-Caught 'T15 L152 && 賦值串到背景子 shell' (New-Payload 'Bash' @{ command = 'PY=./py && V=/v && ( for i in 1 2; do $PY a.py; done ) & ( $PY b.py ) & wait' }) 'L152'
  Assert-Clean 'T15 L152 賦值用分號分隔' (New-Payload 'Bash' @{ command = 'PY=./py; V=/v; ( for i in 1 2; do $PY a.py; done ) & ( $PY b.py ) & wait' })

  Assert-Caught 'T16 L123 PowerShell 變數只差大小寫' (New-Payload 'PowerShell' @{ command = '$SB = ''C:/sandbox''; $sb = New-Object Text.StringBuilder; $SB' }) 'L123'
  Assert-Caught 'T16 L123 PowerShell 單字母函式名' (New-Payload 'PowerShell' @{ command = 'function H { param($x) $x }; H 1' }) 'L123'
  Assert-Clean 'T16 L123 變數名唯一、函式名完整' (New-Payload 'PowerShell' @{ command = '$SandboxDir = ''C:/sandbox''; $builder = New-Object Text.StringBuilder; function Get-Thing { 1 }' })

  Assert-Caught 'T17 L171 L175 grep -c 量 CR' (New-Payload 'Bash' @{ command = 'grep -c $''\r'' file.txt' }) 'L171'
  Assert-Clean 'T17 L171 L175 tr -cd 位元組計數' (New-Payload 'Bash' @{ command = 'tr -cd ''\r'' < file.txt | wc -c' })
  Assert-Caught 'T17 L50 Out-String 量 CRLF' (New-Payload 'PowerShell' @{ command = '(git show :a.sh | Out-String).Split("`r`n").Count' }) 'L50'
  Assert-Clean 'T17 L50 L171 真實樣本 Import-Csv 路徑含 \r 開頭檔名(誤報回歸)' (New-Payload 'PowerShell' @{ command = '$r = Import-Csv C:\Users\USER\data\runs.csv | Out-String; ($r[0].psobject.Properties | Select-Object -First 1)' })
  Assert-Clean 'T17 L50 L171 真實樣本 Get-Content + Select-Object(誤報回歸)' (New-Payload 'PowerShell' @{ command = '$s = Get-Content C:\Users\USER\logs\stream.jsonl; $s | Select-Object -First 3 | Out-String' })
  Assert-Clean 'T17 L50 git ls-files --eol'(New-Payload 'PowerShell' @{ command = 'git ls-files --eol' })

  Assert-Caught 'T18 L178 Python write_text 無 newline' (New-Payload 'Bash' @{ command = 'python -c "import pathlib; pathlib.Path(''a.py'').write_text(''x'')"' }) 'L178'
  Assert-Clean 'T18 L178 open 指定 newline' (New-Payload 'Bash' @{ command = 'python -c "open(''a.py'', ''w'', newline=''\n'').write(''x'')"' })

  Assert-Caught 'T19 L183 grep 錨定行首找 agent-logs' (New-Payload 'Bash' @{ command = 'git diff --name-only a..b | grep -c ''^agent-logs/''' }) 'L183'
  Assert-Clean 'T19 L183 quotePath=false 且不錨定' (New-Payload 'Bash' @{ command = 'git -c core.quotePath=false diff --name-only a..b | grep -c ''agent-logs/''' })

  Assert-Clean 'T20 L245 單引號裡的 UNC 雙反斜線(bash 原樣保留)' (New-Payload 'Bash' @{ command = 'echo ''\\server\share\x''' })
  Assert-Caught 'T20 L245 雙引號裡的 UNC 雙反斜線' (New-Payload 'Bash' @{ command = 'ls "\\server\share\x"' }) 'L245'
  Assert-Caught 'T20 L245 雙引號裡的單引號不算單引號字串' (New-Payload 'Bash' @{ command = 'python -c "print(''C:\\Users\\x'')"' }) 'L245'
  Assert-Clean 'T20 L245 單引號裡的雙反斜線磁碟路徑' (New-Payload 'Bash' @{ command = 'python -c ''print(r"C:\\Users\\x")''' })
  Assert-Clean 'T20 L245 PowerShell 工具同樣字面值不檢查' (New-Payload 'PowerShell' @{ command = 'Write-Output ''\\server\share\x''' })
  Assert-Clean 'T20 L245 Bash 用正斜線' (New-Payload 'Bash' @{ command = 'echo //server/share/x' })

  # 檢查 4:指令明確寫檔的目標,對該檔做檔案面檢查
  $redirTarget = Write-FixtureText 'redir-mixed.txt' ("a`r`nb`nc`r`n")
  Assert-Caught 'T21 L98 L178 重導向目標檔行尾混雜' (New-Payload 'Bash' @{ command = ('echo hi >> ' + $redirTarget.Replace('\', '/')) }) 'L98'
  $setTarget = Write-FixtureText 'set-fffd.txt' ("x" + [char]0xFFFD + "`n")
  Assert-Caught 'T21 L149 Set-Content 目標檔含 U+FFFD' (New-Payload 'PowerShell' @{ command = ('Set-Content -Path ''' + $setTarget + ''' -Value x') }) 'L149'
  $redirOk = Write-FixtureText 'redir-ok.txt' "a`nb`n"
  Assert-Clean 'T21 L98 重導向目標檔乾淨' (New-Payload 'Bash' @{ command = ('echo hi >> ' + $redirOk.Replace('\', '/')) })
  Assert-Clean 'T21 檔案面 重導向到不存在的檔' (New-Payload 'Bash' @{ command = ('echo hi > ' + $tmp.Replace('\', '/') + '/nothing-here.txt') })
  $binTarget = Write-FixtureBytes 'blob.dat' ([byte[]](0, 1, 2, 0xFF, 0xFE, 0, 8, 12))
  # 只報「這次動作造成的」行尾不一致(L98 L178)
  $preMixed = Write-FixtureText 'pre-mixed.txt' ("a`r`nb`nc`nd`ne`n")
  Assert-Clean 'T22 L98 原本就混雜的檔,Edit 行尾一致 -> 不報' (New-Payload 'Edit' @{ file_path = $preMixed; old_string = 'x'; new_string = 'd' })
  $lfBase = Write-FixtureText 'lf-crlf-region.txt' ("l1`nl2`nl3`nNEW1`r`nNEW2`r`nl4`nl5`n")
  Assert-Caught 'T22 L98 L178 LF 檔用 CRLF new_string -> 報' (New-Payload 'Edit' @{ file_path = $lfBase; old_string = 'x'; new_string = "NEW1`r`nNEW2" }) 'L98'
  $writeMixedOk = Write-FixtureText 'write-ok-premixed.txt' ("a`r`nb`nc`n")
  Assert-Clean 'T22 L98 Write content 本身一致(檔案舊混雜無關)' (New-Payload 'Write' @{ file_path = $writeMixedOk; content = "a`r`nb`nc`n".Replace("`r`n", "`n") })
  $bigLf = ((1..5000 | ForEach-Object { 'line ' + $_ }) -join "`n") + "`n"
  $bigTailBad = Write-FixtureText 'big-tail-bad.txt' ($bigLf + "appended`r`nappended2`r`n")
  Assert-Caught 'T22 L98 L178 指令追加的檔尾行尾與其餘不同 -> 報' (New-Payload 'Bash' @{ command = ('echo x >> ' + $bigTailBad.Replace('\', '/')) }) 'L98'
  $bigPre = Write-FixtureText 'big-pre-mixed.txt' ("old`r`nold2`r`n" + $bigLf + "appended`n")
  Assert-Clean 'T22 L98 指令追加,舊 CRLF 在檔頭、檔尾一致 -> 不報' (New-Payload 'Bash' @{ command = ('echo x >> ' + $bigPre.Replace('\', '/')) })
  # BOM:檔案有 UTF-8 BOM、Write content 沒有 BOM -> 不得誤報沒逐字落檔
  $bomBytes = [byte[]](0xEF, 0xBB, 0xBF) + $utf8.GetBytes("abc`n")
  $bomFile = Write-FixtureBytes 'bom.txt' $bomBytes
  Assert-Clean 'T23 L106 檔案有 BOM、Write content 無 BOM -> 不報' (New-Payload 'Write' @{ file_path = $bomFile; content = "abc`n" })
  Assert-Clean 'T21 二進位檔(含 NUL)跳過'(New-Payload 'Bash' @{ command = ('echo hi > ' + $binTarget.Replace('\', '/')) })

  # ---- fail-open ----
  $r = Invoke-Hook ''
  Assert-That 'T30 fail-open: stdin 空 -> exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Hook 'this is not json'
  Assert-That 'T31 fail-open: stdin 不是 JSON -> exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Hook ''
  Assert-That 'T35 邊界: 空 stdin -> exit 0 且 stderr 無 Traceback' ($r.Code -eq 0 -and $r.Err -notmatch 'Traceback') $r.Err
  $r = Invoke-Hook '{'
  Assert-That 'T36 邊界: 壞 JSON "{" -> exit 0 且 stderr 無 Traceback' ($r.Code -eq 0 -and $r.Err -notmatch 'Traceback') $r.Err
  Assert-Clean 'T32 fail-open: file_path 不存在' (New-Payload 'Write' @{ file_path = (Join-Path $tmp 'no-such\file.txt'); content = 'x' })
  Assert-Clean 'T33 fail-open: tool_name 是 Read' (New-Payload 'Read' @{ file_path = $mixed })
  Assert-Clean 'T33 fail-open: tool_name 是 Glob' (New-Payload 'Glob' @{ pattern = '*.md' })
  Assert-Clean 'T34 fail-open: JSON 缺 tool_input' '{"tool_name":"Write"}'

  # ---- 效能:乾淨 Write payload 跑 10 次平均 <1 秒 ----
  $perfPayload = New-Payload 'Write' @{ file_path = $lfOnly; content = 'line1' }
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  for ($n = 0; $n -lt 10; $n++) { [void](Invoke-Hook $perfPayload) }
  $sw.Stop()
  $avgMs = [math]::Round($sw.Elapsed.TotalMilliseconds / 10, 0)
  Write-Output ('INFO  T40 average over 10 runs: ' + $avgMs + ' ms')
  Assert-That 'T40 效能:乾淨 Write payload 平均 <1000 ms' ($avgMs -lt 1000) ('avg=' + $avgMs)
}
finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Output ("RESULT  pass=$($script:pass) fail=$($script:fail)")
if ($script:fail -gt 0) { exit 1 }
exit 0
