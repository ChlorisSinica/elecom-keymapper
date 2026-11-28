$ErrorActionPreference = 'Stop'
$mapperInstall = Join-Path $env:ProgramFiles 'ELECOM\MouseAssistant'
$mapperAllowed = @((Join-Path $mapperInstall 'MouseAssistant.exe'), (Join-Path $mapperInstall 'MouseAssistantUi.exe'))
$mapperSession = [System.Diagnostics.Process]::GetCurrentProcess().SessionId
$mapperTargets = @(Get-CimInstance Win32_Process | Where-Object { $_.SessionId -eq $mapperSession -and $_.ExecutablePath -and $_.ExecutablePath -in $mapperAllowed })
foreach ($mapperTarget in $mapperTargets) {
    $mapperProcess = Get-Process -Id $mapperTarget.ProcessId -ErrorAction SilentlyContinue
    if ($null -ne $mapperProcess) { $null = $mapperProcess.CloseMainWindow() }
}
# Give the application time to close and persist its settings.
$mapperDeadline = [DateTime]::UtcNow.AddSeconds(2)
while ([DateTime]::UtcNow -lt $mapperDeadline) {
    $mapperRunning = @($mapperTargets | Where-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue })
    if ($mapperRunning.Count -eq 0) { break }
    Start-Sleep -Milliseconds 100
}
foreach ($mapperTarget in $mapperTargets) {
    # Recheck both PID and executable path immediately before stopping.
    $mapperCurrent = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + [int]$mapperTarget.ProcessId)
    if ($null -ne $mapperCurrent -and $mapperCurrent.SessionId -eq $mapperSession -and $mapperCurrent.ExecutablePath -in $mapperAllowed) {
        Stop-Process -Id $mapperCurrent.ProcessId -Force -ErrorAction Stop
    }
}
$mapperRemaining = @(Get-CimInstance Win32_Process | Where-Object { $_.SessionId -eq $mapperSession -and $_.ExecutablePath -and $_.ExecutablePath -in $mapperAllowed })
if ($mapperRemaining.Count -ne 0) { throw 'Mouse Assistant could not be stopped.' }
@{ stopped = $mapperTargets.Count } | ConvertTo-Json -Compress
