<#
.SYNOPSIS
    Stops PWeb Deployment. Data (database, build archives, sites, certificates) is kept.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\stop.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\stop.ps1 -RemoveData
#>
[CmdletBinding()]
param(
    # Also delete every volume: accounts, projects, build archives, sites and the local CA.
    [switch]$RemoveData
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if ($RemoveData) {
    $answer = Read-Host "This deletes every account, project, build and site of this stack. Type DELETE to continue"
    if ($answer -cne "DELETE") {
        Write-Host "Nothing was deleted."
        exit 1
    }
    docker compose down --volumes --remove-orphans
} else {
    docker compose down --remove-orphans
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "Stopped." -ForegroundColor Green
