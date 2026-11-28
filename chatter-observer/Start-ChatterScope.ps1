$ErrorActionPreference = 'Stop'
$chatterPython = (Get-Command python.exe -ErrorAction Stop).Source
$chatterPythonw = Join-Path (Split-Path $chatterPython) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $chatterPythonw)) { $chatterPythonw = $chatterPython }
$chatterScript = Join-Path $PSScriptRoot 'server.py'
Start-Process -FilePath $chatterPythonw -ArgumentList ('"' + $chatterScript + '"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
