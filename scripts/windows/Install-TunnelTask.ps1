#Requires -Version 7
<#
.SYNOPSIS
Optional: keep the SSH tunnel open from logon. The launcher also opens it on demand.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$TaskName = "SekidokiMemory-Tunnel",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"

if (-not (Test-Path $pythonw)) {
    throw "Missing $pythonw. Run 'uv sync --locked' in $root first."
}
if (-not $Force -and (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) {
    throw "Task '$TaskName' already exists. Use -Force to replace it."
}

$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument "`"$root\Keep-SekidokiTunnel.pyw`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

if ($PSCmdlet.ShouldProcess($TaskName, "Register scheduled task")) {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Force:$Force | Out-Null
    Write-Host "Registered '$TaskName'. It starts at next logon."
}
