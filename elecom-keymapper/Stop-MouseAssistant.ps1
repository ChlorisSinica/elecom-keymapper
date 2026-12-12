param([string]$InstallPath = (Join-Path $env:ProgramFiles 'ELECOM\MouseAssistant'))
$ErrorActionPreference = 'Stop'
$mapperService = Join-Path $InstallPath 'MouseAssistant.exe'
$mapperAllowed = @($mapperService, (Join-Path $InstallPath 'MouseAssistantUi.exe'))
$mapperSession = [System.Diagnostics.Process]::GetCurrentProcess().SessionId
function Get-MapperProcesses {
    # Same session and exact executable path. Re-read every time: PIDs can be reused.
    @(Get-CimInstance Win32_Process -Filter "Name = 'MouseAssistant.exe' OR Name = 'MouseAssistantUi.exe'" |
        Where-Object { $_.SessionId -eq $mapperSession -and $_.ExecutablePath -and $_.ExecutablePath -in $mapperAllowed })
}
$mapperTargets = @(Get-MapperProcesses)
foreach ($mapperTarget in $mapperTargets) {
    $mapperProcess = Get-Process -Id $mapperTarget.ProcessId -ErrorAction SilentlyContinue
    if ($null -ne $mapperProcess) { $null = $mapperProcess.CloseMainWindow() }
}
# Give the application time to close and persist its settings.
$mapperDeadline = [DateTime]::UtcNow.AddSeconds(2)
while ([DateTime]::UtcNow -lt $mapperDeadline -and @(Get-MapperProcesses).Count -ne 0) {
    Start-Sleep -Milliseconds 100
}
# Termination is asynchronous, and MouseAssistant.exe can relaunch its UI while it is
# still running. Stop it first, then keep stopping whatever remains until nothing is left.
$mapperFailure = $null
$mapperDeadline = [DateTime]::UtcNow.AddSeconds(10)
while ($true) {
    $mapperRemaining = @(Get-MapperProcesses)
    if ($mapperRemaining.Count -eq 0 -or [DateTime]::UtcNow -ge $mapperDeadline) { break }
    foreach ($mapperCurrent in ($mapperRemaining | Sort-Object { $_.ExecutablePath -ne $mapperService })) {
        try { Stop-Process -Id $mapperCurrent.ProcessId -Force -ErrorAction Stop }
        catch {
            # Already exiting is fine; anything else is reported if the process stays.
            if (Get-Process -Id $mapperCurrent.ProcessId -ErrorAction SilentlyContinue) { $mapperFailure = $_.Exception.Message }
        }
    }
    Start-Sleep -Milliseconds 200
}
if ($mapperRemaining.Count -ne 0) {
    $mapperNames = ($mapperRemaining | ForEach-Object { $_.Name + ' (PID ' + $_.ProcessId + ')' }) -join ', '
    if ($mapperFailure) { $mapperNames += ' / ' + $mapperFailure }
    throw ('Mouse Assistant could not be stopped: ' + $mapperNames)
}
@{ stopped = $mapperTargets.Count } | ConvertTo-Json -Compress
