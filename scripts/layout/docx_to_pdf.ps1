<#
.SYNOPSIS
  Convert a .docx to PDF through Word COM. Read-only, windowless; quits only the Word it started.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Docx,
    [Parameter(Mandatory = $true)][string]$PdfPath
)
$ErrorActionPreference = 'Stop'
$Docx = (Resolve-Path $Docx).Path
$app = New-Object -ComObject Word.Application
$doc = $null
try {
    $app.Visible = $false
    $app.DisplayAlerts = 0
    $doc = $app.Documents.Open($Docx, $false, $true, $false)
    $doc.ExportAsFixedFormat($PdfPath, 17)
}
finally {
    if ($doc) { $doc.Close(0); [void][Runtime.InteropServices.Marshal]::ReleaseComObject($doc) }
    if ($app.Documents.Count -eq 0) { $app.Quit() }
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app)
}
