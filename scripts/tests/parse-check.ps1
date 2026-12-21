# parse-check.ps1 -- syntax gate: parse every .ps1 under the hooks and scripts folders (recursive).
# Exit 0 = every file parses; 1 = at least one parse error (the file names are listed) or nothing to check.
# Usage: pwsh -NoProfile -File C:\Users\USER\.claude\scripts\tests\parse-check.ps1
# Output is ASCII on purpose: the console code page differs between callers (41-lessons L110).

$ErrorActionPreference = 'Stop'
$roots = @('C:\Users\USER\.claude\hooks', 'C:\Users\USER\.claude\scripts')

$files = @()
foreach ($root in $roots) {
    if (-not (Test-Path -LiteralPath $root)) {
        Write-Output "MISSING FOLDER: $root"
        exit 1
    }
    $files += @(Get-ChildItem -LiteralPath $root -Recurse -File | Where-Object { $_.Extension -eq '.ps1' })
}
if ($files.Count -eq 0) {
    Write-Output 'NO .ps1 FILES FOUND'
    exit 1
}

$badCount = 0
foreach ($file in $files) {
    $astTokens = $null
    $parseErrors = $null
    try {
        [void][System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$astTokens, [ref]$parseErrors)
    } catch {
        $badCount++
        Write-Output "PARSE ERROR: $($file.FullName) :: cannot read: $($_.Exception.Message)"
        continue
    }
    if (@($parseErrors).Count -gt 0) {
        $badCount++
        Write-Output "PARSE ERROR: $($file.FullName)"
        foreach ($parseError in @($parseErrors | Select-Object -First 3)) {
            Write-Output ('  line {0}: {1}' -f $parseError.Extent.StartLineNumber, $parseError.Message)
        }
    }
}

if ($badCount -gt 0) {
    Write-Output "FAILED: $badCount of $($files.Count) files have parse errors"
    exit 1
}
Write-Output "OK: $($files.Count) .ps1 files parsed, 0 errors"
exit 0
