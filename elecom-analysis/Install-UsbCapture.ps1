# Open the verified official installer interactively. Windows may request UAC consent.
$ErrorActionPreference = 'Stop'
$usbSetupFile = Join-Path $PSScriptRoot 'tools\usbpcap\USBPcapSetup-1.5.4.0.exe'
$usbSetupExpected = '87a7edf9bbbcf07b5f4373d9a192a6770d2ff3add7aa1e276e82e38582ccb622'
if (-not (Test-Path -LiteralPath $usbSetupFile)) { throw 'Prepared USBPcap installer not found.' }
$usbSetupHash = (Get-FileHash -LiteralPath $usbSetupFile -Algorithm SHA256).Hash.ToLowerInvariant()
if ($usbSetupHash -ne $usbSetupExpected) { throw 'Installer hash differs from the verified official download.' }
$usbSetupSignature = Get-AuthenticodeSignature -LiteralPath $usbSetupFile
if ($usbSetupSignature.Status -ne 'Valid') { throw ('Installer signature is not valid: ' + $usbSetupSignature.Status) }
if (Get-CimInstance Win32_SystemDriver | Where-Object Name -EQ 'USBPcap') {
    Write-Output 'USBPcap driver already exists. Run Prepare-UsbCapture.ps1 to inspect its state.'
    return
}
Write-Output 'Opening USBPcap 1.5.4.0 setup. Complete the Windows administrator prompt and installer.'
Write-Output 'The installer changes the USB capture driver configuration. Plan a Windows restart after installation.'
# Visible window is intentional: the user must operate UAC and the installer.
$usbSetupProcess = Start-Process -FilePath $usbSetupFile -Verb RunAs -WindowStyle Normal -PassThru -Wait
Write-Output ('Installer exit code: ' + $usbSetupProcess.ExitCode)
Write-Output 'After installation and a restart, run Prepare-UsbCapture.ps1 again.'
