# Run once from Administrator PowerShell to release a render stuck past its five-hour budget.
# Keeps all videos and publication claims. Does not start publishing or send notifications.
[CmdletBinding()]
param([string]$HomeDir = 'D:\histold', [switch]$InspectOnly)
$ErrorActionPreference = 'Stop'
$StatusPath = Join-Path $HomeDir 'control\local-publish-status.json'
$Status = Get-Content -LiteralPath $StatusPath -Raw | ConvertFrom-Json
$Started = [datetimeoffset]::Parse($Status.started)
if (((Get-Date).ToUniversalTime() - $Started.UtcDateTime).TotalHours -lt 5.5) {
    throw 'The active publish has not exceeded its budget; leave it running.'
}
if ($Status.kind -ne 'publish (made ahead)' -or $Status.slot -notmatch '^\d{4}-\d{2}-\d{2}T\d{2}$') {
    throw 'This recovery is only for an expired made-ahead render.'
}
$ExpectedScript = Join-Path $Status.root 'scripts\run_local_publish.py'
$Candidates = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq 'python.exe' -and $_.CommandLine -and
    $_.CommandLine.Contains($ExpectedScript) -and $_.CommandLine.Contains('--ahead') -and
    $_.CommandLine.Contains($Status.slot) -and
    [math]::Abs(($_.CreationDate.ToUniversalTime() - $Started.UtcDateTime).TotalMinutes) -lt 2
})
if (-not $Candidates) { throw 'No matching stalled runner is visible. Use Administrator PowerShell; do not remove its lock blindly.' }
$Candidates | Select-Object ProcessId, ParentProcessId, CreationDate, CommandLine | Format-List
if ($InspectOnly) { return }
$Admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $Admin) { throw 'Administrator PowerShell is needed to stop this elevated runner.' }
$Roots = @($Candidates | Where-Object { $_.ParentProcessId -notin $Candidates.ProcessId })
foreach ($Entry in $Roots) {
    & taskkill.exe /PID $Entry.ProcessId /T /F
    if ($LASTEXITCODE -ne 0) { throw 'The runner tree could not be stopped. Its lock was retained.' }
}
if (@(Get-Process -Id $Candidates.ProcessId -ErrorAction SilentlyContinue).Count) {
    throw 'The runner is still active. Its lock was retained.'
}
$Lock = Join-Path $HomeDir 'control\local-publish.lock'
if (Test-Path -LiteralPath $Lock) {
    if ((Get-Item -LiteralPath $Lock).LastWriteTimeUtc -gt $Started.UtcDateTime) {
        throw 'A newer runner owns the lock; leave it in place.'
    }
    Move-Item -LiteralPath $Lock -Destination ($Lock + '.recovered-' + (Get-Date -Format 'yyyyMMddHHmmss'))
}
Write-Output 'Stopped the expired render and archived its lock. Video files and publication claims were retained.'
