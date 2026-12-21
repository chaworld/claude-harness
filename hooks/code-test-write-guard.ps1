# code-test-write-guard.ps1 — PreToolUse hook (Write|Edit|NotebookEdit), attached via agents\code-test.md frontmatter
# Allows writes only inside the code-test sandbox:
#   C:\Users\USER\AppData\Local\Temp\claude\...\code-test-sandbox\...  (case-insensitive, both conditions required)
# Anything else => exit 2 (blocked). Spec: C:\Users\USER\Desktop\Qualiow借鏡-修改提案.md P3.
# Fail-closed by design (opposite of harness-guard.ps1): empty stdin, JSON parse error or missing path => exit 2.
# Reason: this hook only runs while code-test is active and is its only hard fence; a false block is cheaper than a leak.
# stderr is English on purpose (avoids the Big5 stderr mojibake seen with claim-guard).
$allowedRoot = 'C:\Users\USER\AppData\Local\Temp\claude\'
$sandboxPart = '\code-test-sandbox\'
$rootHint = "Allowed root: $allowedRoot (path must contain $sandboxPart)"
$ignoreCase = [System.StringComparison]::OrdinalIgnoreCase

function Block([string]$reason) {
  [Console]::Error.WriteLine("BLOCKED by code-test-write-guard: $reason")
  exit 2
}

try {
  # Read stdin as UTF-8 explicitly: [Console]::In uses the console code page (cp950 here) and mangles CJK payloads (41-lessons L110/L111).
  $reader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)
  $raw = $reader.ReadToEnd()
  if (-not $raw) { Block "empty stdin (fail-closed). $rootHint" }
  $payload = $raw | ConvertFrom-Json -ErrorAction Stop
  $targetPath = $payload.tool_input.file_path
  if (-not $targetPath) { $targetPath = $payload.tool_input.notebook_path }
  if (-not $targetPath) { Block "no file_path/notebook_path in tool_input (fail-closed). $rootHint" }

  # Normalize separators and resolve '..' first, so a path like 'sandbox\..\..\x' cannot escape the checks below.
  $full = [System.IO.Path]::GetFullPath(($targetPath -replace '/', '\'))
  if ($full.StartsWith($allowedRoot, $ignoreCase) -and $full.IndexOf($sandboxPart, $ignoreCase) -ge 0) { exit 0 }
  Block "'$full' is outside the sandbox. Allowed root: $allowedRoot (path must also contain $sandboxPart)"
} catch {
  Block "could not evaluate input (fail-closed): $($_.Exception.Message)"
}
