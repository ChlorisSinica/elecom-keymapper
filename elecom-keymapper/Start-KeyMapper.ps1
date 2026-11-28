$ErrorActionPreference = 'Stop'
# Usually start from the "EX-G Launcher" shortcut or "EX-G Launcher.pyw" instead:
# Windows PowerShell's default execution policy refuses to run this .ps1 file.
$mapperLauncher = Join-Path $env:SystemRoot 'pyw.exe'  # Follows the newest installed Python.
if (-not (Test-Path -LiteralPath $mapperLauncher)) {
    $mapperPython = (Get-Command python.exe -ErrorAction Stop).Source
    $mapperLauncher = Join-Path (Split-Path $mapperPython) 'pythonw.exe'
    if (-not (Test-Path -LiteralPath $mapperLauncher)) { $mapperLauncher = $mapperPython }
}
$mapperScript = Join-Path $PSScriptRoot 'mapper_web.py'
# Keep the local helper hidden; the interactive UI opens in the default browser.
Start-Process -FilePath $mapperLauncher -ArgumentList ('"' + $mapperScript + '"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
