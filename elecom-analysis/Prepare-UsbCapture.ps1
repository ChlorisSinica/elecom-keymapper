# Inspect the target USB path and capture prerequisites. Does not install drivers.
$ErrorActionPreference = 'Stop'
$usbTaskTargets = @(Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\VID_056E&PID_013D\*' })
$usbTaskTopology = @()
foreach ($usbTaskTarget in $usbTaskTargets) {
    $usbTaskId = $usbTaskTarget.InstanceId
    $usbTaskChain = @()
    for ($usbTaskDepth = 0; $usbTaskDepth -lt 8 -and $usbTaskId; $usbTaskDepth++) {
        $usbTaskDevice = Get-PnpDevice -InstanceId $usbTaskId -ErrorAction SilentlyContinue
        $usbTaskProperties = @(Get-PnpDeviceProperty -InstanceId $usbTaskId -KeyName 'DEVPKEY_Device_Parent','DEVPKEY_Device_LocationPaths','DEVPKEY_Device_LocationInfo','DEVPKEY_Device_Service' -ErrorAction SilentlyContinue)
        $usbTaskNode = [ordered]@{ instance_id = $usbTaskId; name = $usbTaskDevice.FriendlyName }
        foreach ($usbTaskProperty in $usbTaskProperties) { $usbTaskNode[$usbTaskProperty.KeyName] = $usbTaskProperty.Data }
        $usbTaskChain += $usbTaskNode
        $usbTaskParent = ($usbTaskProperties | Where-Object KeyName -EQ 'DEVPKEY_Device_Parent').Data
        if ($usbTaskParent -eq $usbTaskId) { break }
        $usbTaskId = $usbTaskParent
    }
    $usbTaskTopology += ,$usbTaskChain
}
$usbTaskInstaller = Join-Path $PSScriptRoot 'tools\usbpcap\USBPcapSetup-1.5.4.0.exe'
$usbTaskInstallerInfo = $null
if (Test-Path -LiteralPath $usbTaskInstaller) {
    $usbTaskSignature = Get-AuthenticodeSignature -LiteralPath $usbTaskInstaller
    $usbTaskInstallerInfo = [ordered]@{
        path = $usbTaskInstaller
        sha256 = (Get-FileHash -LiteralPath $usbTaskInstaller -Algorithm SHA256).Hash.ToLowerInvariant()
        signature_status = [string]$usbTaskSignature.Status
        signer = $usbTaskSignature.SignerCertificate.Subject
        official_url = 'https://github.com/desowin/usbpcap/releases/download/1.5.4.0/USBPcapSetup-1.5.4.0.exe'
        executed = $false
    }
}
$usbTaskDrivers = @(Get-CimInstance Win32_SystemDriver | Where-Object Name -EQ 'USBPcap' | Select-Object Name,State,PathName)
$usbTaskResult = [ordered]@{
    recorded_utc = [DateTimeOffset]::UtcNow.ToString('o')
    target = 'VID_056E&PID_013D'
    topology = $usbTaskTopology
    capture_drivers = $usbTaskDrivers
    installer = $usbTaskInstallerInfo
    installed_or_restarted_by_script = $false
    limitation = 'USBPcap device number and USB address must be checked after driver installation; PnP hub numbers are not USBPcap numbers.'
}
$usbTaskOutput = Join-Path $PSScriptRoot 'usb-preparation.json'
$usbTaskResult | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $usbTaskOutput -Encoding utf8
Write-Output ('Saved: ' + $usbTaskOutput)
Write-Output ('Target receivers: ' + $usbTaskTargets.Count + '; USBPcap drivers: ' + $usbTaskDrivers.Count)
if ($usbTaskInstallerInfo) { Write-Output ('Installer signature: ' + $usbTaskInstallerInfo.signature_status) }
