param([switch]$Usb)
$ErrorActionPreference = 'Stop'
$observerPython = (Get-Command python.exe -ErrorAction Stop).Source
$observerPythonw = Join-Path (Split-Path $observerPython) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $observerPythonw)) { $observerPythonw = $observerPython }
$observerScript = Join-Path $PSScriptRoot 'observer_gui.py'
# This is the interactive window the user operates; no console is required.
if ($Usb) {
    # USBPcap capture access requires administrator privileges; normal Windows UAC.
    Start-Process -FilePath $observerPythonw -ArgumentList ('"' + $observerScript + '"') -WorkingDirectory $PSScriptRoot -Verb RunAs
} else {
    Start-Process -FilePath $observerPythonw -ArgumentList ('"' + $observerScript + '"') -WorkingDirectory $PSScriptRoot
}
