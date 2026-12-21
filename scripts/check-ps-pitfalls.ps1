#Requires -Version 7
# check-ps-pitfalls.ps1 — 靜態檢查 PowerShell 腳本的三種語意陷阱(不執行被檢查的腳本,只用 AST)
#   PS1 別名撞名:函式名與內建別名同名(不分大小寫)。別名優先於函式,函式不會被呼叫(教訓 L139、L174)。
#   PS2 大小寫撞名:同一函式(或腳本頂層)內,同名但大小寫寫法不同的變數(PowerShell 變數不分大小寫,L264)。
#       只比名稱本體(忽略 $script: 等範圍前綴);略過 $env: 這類磁碟限定變數與自動/偏好變數。
#   PS3 磁碟限定變數誤判:雙引號字串內 `$名稱:` 後接字元(例 "$p:0"),名稱被當成磁碟代號(L279)。
#       大括號寫法 ${名稱}:、子運算式 $(...)、$env/$script 等範圍前綴與單一磁碟代號不報。
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\scripts\check-ps-pitfalls.ps1 -Path <檔或目錄,可逗號分隔> [-Allow <允許清單>] [-Root <相對路徑基準>]
#   允許清單:每行 `相對路徑|規則代號|名稱`(相對 -Root、正斜線、不分大小寫;PS2 的名稱用小寫),`#` 開頭為註解。
# 輸出:每筆一行 `路徑:行號 規則代號 名稱 說明`,結尾一行計數。exit 0 = 無未允許的發現;1 = 有;2 = 有檔解析失敗。
# 別名清單取自 `pwsh -NoProfile` 子行程的 Get-Alias(本機實況)。
# 已知限制(靜態判不出,不涵蓋):
#   - `return` 展開單元素陣列(L200);函式回傳 @(x) 時呼叫端拿到的是純量。
#   - 動態建立的別名(Set-Alias / New-Alias 在執行期才發生)。
#   - 動態變數名(Set-Variable -Name $x、$ExecutionContext 操作)。
param(
  [Parameter(Mandatory)][string[]]$Path,
  [string]$Allow,
  [string]$Root = 'C:\Users\USER\.claude'
)

$ErrorActionPreference = 'Stop'

# 自動變數與偏好變數:大小寫寫法不一致不算陷阱
$skipVarNames = @(
  '_', 'true', 'false', 'null', 'args', 'psitem', 'input', 'matches', 'pscmdlet', 'psscriptroot', 'pscommandpath',
  'myinvocation', 'lastexitcode', 'error', 'host', 'home', 'pwd', 'pid', 'stacktrace', 'foreach', 'switch',
  'executioncontext', 'this', 'profile', 'shellid', 'psversiontable', 'iswindows', 'islinux', 'ismacos', 'psboundparameters',
  'erroractionpreference', 'warningpreference', 'verbosepreference', 'debugpreference', 'informationpreference',
  'progresspreference', 'confirmpreference', 'whatifpreference', 'outputencoding', 'psdefaultparametervalues'
)

# PS3 不報的範圍前綴與磁碟名稱
$scopeDriveNames = @('env', 'script', 'global', 'local', 'private', 'using', 'function', 'variable', 'alias')

function Split-PathArgument([string[]]$Items) {
  $out = New-Object System.Collections.Generic.List[string]
  foreach ($item in $Items) {
    foreach ($piece in ($item -split ',')) {
      $t = $piece.Trim().Trim('"').Trim("'")
      if ($t) { $out.Add($t) }
    }
  }
  return , $out.ToArray()
}

function Get-LocalAliasName {
  $raw = & pwsh -NoProfile -Command 'Get-Alias | ForEach-Object { $_.Name }'
  $set = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
  foreach ($line in $raw) { if ($line) { [void]$set.Add($line.Trim()) } }
  return , $set
}

function Format-DisplayPath([string]$FullPath) {
  $rootFull = [IO.Path]::GetFullPath($Root).TrimEnd('\')
  if ($FullPath.StartsWith($rootFull + '\', [StringComparison]::OrdinalIgnoreCase)) {
    return $FullPath.Substring($rootFull.Length + 1).Replace('\', '/')
  }
  return $FullPath
}

function Read-AllowList([string]$AllowFile) {
  $set = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
  if (-not $AllowFile) { return , $set }
  foreach ($line in (Get-Content -LiteralPath $AllowFile -Encoding UTF8)) {
    $t = $line.Trim()
    if (-not $t -or $t.StartsWith('#')) { continue }
    $parts = $t -split '\|'
    if ($parts.Count -lt 3) { continue }
    [void]$set.Add(($parts[0].Trim().Replace('\', '/') + '|' + $parts[1].Trim() + '|' + $parts[2].Trim()))
  }
  return , $set
}

function Get-NearestFunctionAst($Node) {
  $p = $Node.Parent
  while ($null -ne $p) {
    if ($p -is [System.Management.Automation.Language.FunctionDefinitionAst]) { return $p }
    $p = $p.Parent
  }
  return $null
}

# 回傳 @{ Parse = 解析錯誤陣列; Findings = 發現陣列 },每個發現 = @{ Line; Rule; Name; Message }
function Test-PsFile([string]$File, $AliasSet) {
  $tokens = $null; $errs = $null
  $ast = [System.Management.Automation.Language.Parser]::ParseFile($File, [ref]$tokens, [ref]$errs)
  if ($errs -and $errs.Count -gt 0) {
    return @{ Parse = @($errs | ForEach-Object { @{ Line = $_.Extent.StartLineNumber; Message = $_.Message } }); Findings = @() }
  }
  $found = New-Object System.Collections.Generic.List[object]

  # PS1:函式名(去掉 global: 之類的範圍前綴)撞內建別名
  $funcs = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)
  foreach ($fn in $funcs) {
    $bare = ($fn.Name -replace '^[A-Za-z]+:', '')
    if ($AliasSet.Contains($bare)) {
      $found.Add(@{ Line = $fn.Extent.StartLineNumber; Rule = 'PS1'; Name = $bare.ToLowerInvariant(); Message = "函式名與內建別名同名,別名優先,函式不會被呼叫" })
    }
  }

  # PS2:依所屬函式(或腳本頂層)分組,記下每個名稱(小寫)的各種寫法與首次出現行號
  $scopes = @{}
  $vars = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.VariableExpressionAst] }, $true)
  foreach ($v in $vars) {
    if ($v.VariablePath.IsDriveQualified) { continue }
    $nm = $v.VariablePath.UserPath
    $idx = $nm.LastIndexOf(':')
    if ($idx -ge 0) { $nm = $nm.Substring($idx + 1) }
    if (-not $nm) { continue }
    $lower = $nm.ToLowerInvariant()
    if ($skipVarNames -contains $lower) { continue }
    $owner = Get-NearestFunctionAst $v
    if ($null -eq $owner) {
      $scopeKey = 'TOP'
      $label = '腳本頂層'
    } else {
      $scopeKey = "F:$($owner.Extent.StartOffset)"
      $label = "函式 $($owner.Name)"
    }
    if (-not $scopes.ContainsKey($scopeKey)) { $scopes[$scopeKey] = @{ Label = $label; Names = (New-Object 'System.Collections.Generic.Dictionary[string,object]') } }
    $byName = $scopes[$scopeKey].Names
    if (-not $byName.ContainsKey($lower)) { $byName[$lower] = New-Object 'System.Collections.Generic.Dictionary[string,int]' ([StringComparer]::Ordinal) }
    if (-not $byName[$lower].ContainsKey($nm)) { $byName[$lower][$nm] = $v.Extent.StartLineNumber }
  }
  # 變數名可能叫 keys/values/count:Names 與 $spellings 都是強型別 Dictionary,一律用 get_ 方法取成員,不靠 .Keys 這類屬性語法
  foreach ($scope in $scopes.get_Values()) {
    foreach ($lower in @($scope.Names.get_Keys())) {
      $spellings = $scope.Names[$lower]
      if ($spellings.get_Count() -lt 2) { continue }
      $detail = ((@($spellings.get_Keys()) | ForEach-Object { '$' + $_ + '@' + $spellings[$_] }) -join ' ')
      $first = (@($spellings.get_Values()) | Measure-Object -Minimum).Minimum
      $found.Add(@{ Line = [int]$first; Rule = 'PS2'; Name = $lower; Message = "$($scope.Label) 內變數大小寫寫法不一致(PowerShell 視為同一變數):$detail" })
    }
  }
  # PS3:雙引號字串內 $名稱:後接字元(例 "$p:0")會被當成磁碟限定變數,名稱與冒號之間的 p 變成磁碟代號,值悄悄變空。
  # 大括號寫法 ${名稱}: 與 $(...) 不受影響;已知範圍前綴與單一磁碟代號不報。
  $strVars = $ast.FindAll({
      param($n)
      $n -is [System.Management.Automation.Language.VariableExpressionAst] -and
      $n.Parent -is [System.Management.Automation.Language.ExpandableStringExpressionAst]
    }, $true)
  foreach ($v in $strVars) {
    $userPath = $v.VariablePath.UserPath
    $colon = $userPath.IndexOf(':')
    if ($colon -lt 1 -or $v.Extent.Text.StartsWith('${')) { continue }
    if ($colon + 1 -lt $userPath.Length -and $userPath[$colon + 1] -eq ':') { continue }
    $drive = $userPath.Substring(0, $colon).ToLowerInvariant()
    if ($drive.Length -eq 1 -or $scopeDriveNames -contains $drive) { continue }
    $found.Add(@{ Line = $v.Extent.StartLineNumber; Rule = 'PS3'; Name = $drive; Message = ('雙引號字串內 ' + $v.Extent.Text + ' 的 ' + $drive + ': 被當成磁碟限定變數,冒號要接在變數後請寫成 ${' + $drive + '}:') })
  }
  return @{ Parse = @(); Findings = $found.ToArray() }
}

# ---- 主流程 ----
$targets = New-Object System.Collections.Generic.List[string]
foreach ($p in (Split-PathArgument $Path)) {
  if (-not (Test-Path -LiteralPath $p)) { Write-Output "${p}:0 PARSE 路徑不存在"; exit 2 }
  $item = Get-Item -LiteralPath $p
  if ($item.PSIsContainer) {
    foreach ($f in (Get-ChildItem -LiteralPath $p -Filter '*.ps1' -Recurse -File)) { $targets.Add($f.FullName) }
  } else { $targets.Add($item.FullName) }
}
$targetList = $targets | Sort-Object -Unique

$aliasSet = Get-LocalAliasName
$allowSet = Read-AllowList $Allow
$unallowed = 0; $allowedCount = 0; $parseFail = 0

foreach ($file in $targetList) {
  $display = Format-DisplayPath $file
  $res = Test-PsFile $file $aliasSet
  if ($res.Parse.Count -gt 0) {
    $parseFail++
    foreach ($e in $res.Parse) { Write-Output ("{0}:{1} PARSE 語法錯誤 {2}" -f $display, $e.Line, $e.Message) }
    continue
  }
  foreach ($f in ($res.Findings | Sort-Object { $_.Line })) {
    $key = "$display|$($f.Rule)|$($f.Name)"
    if ($allowSet.Contains($key)) { $allowedCount++; continue }
    $unallowed++
    Write-Output ("{0}:{1} {2} {3} {4}" -f $display, $f.Line, $f.Rule, $f.Name, $f.Message)
  }
}

Write-Output ("檢查 {0} 檔:發現 {1} 筆(已允許 {2} 筆略過),解析失敗 {3} 檔" -f @($targetList).Count, $unallowed, $allowedCount, $parseFail)
if ($parseFail -gt 0) { exit 2 }
if ($unallowed -gt 0) { exit 1 }
exit 0
