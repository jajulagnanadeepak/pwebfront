<#
.SYNOPSIS
    Deploys the latest commit of a git repository on this computer to a PWeb project.

.DESCRIPTION
    For working without GitHub: commit in your local clone, then run this. It bundles HEAD
    (committed work only, never uncommitted changes), copies the bundle into the running
    build worker, and builds it there in the same locked-down build containers as any other
    deployment. A successful production build goes live like a push would, unless the
    project's automatic publishing is paused (after a rollback).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\deploy-local.ps1 -Project shop -Path C:\code\shop
#>
[CmdletBinding()]
param(
    # The project's slug, as shown in its address in the dashboard.
    [Parameter(Mandatory = $true)][string]$Project,
    # A git repository with at least one commit.
    [string]$Path = ".",
    [ValidateSet("production", "preview")][string]$Environment = "production"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$repository = (Resolve-Path $Path).Path

if ($Project -notmatch '^[a-z0-9][a-z0-9-]{0,62}$') { throw "That is not a project slug: $Project" }
$commit = (& git -C $repository rev-parse --short HEAD 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $commit) { throw "$repository is not a git repository with a commit." }
$subject = (& git -C $repository log -1 --format=%s)
$dirty = (& git -C $repository status --porcelain)
if ($dirty) { Write-Host "Uncommitted changes are not deployed; only commit $commit is." -ForegroundColor Yellow }

$bundle = Join-Path $env:TEMP "pweb-$Project-$commit-$PID.bundle"
& git -C $repository bundle create $bundle HEAD 2>$null
if ($LASTEXITCODE -ne 0) { throw "git bundle failed." }

try {
    Write-Host "Deploying $commit ($subject) to $Project ($Environment)"
    # The bundle goes in on standard input, so nothing is written inside the container.
    # Start-Process redirects from the file byte for byte; a PowerShell pipe would not.
    $arguments = @("compose", "exec", "-T", "worker", "python", "-m", "app.worker", "build-local",
        "--project", $Project, "--bundle", "-", "--environment", $Environment)
    $process = Start-Process -FilePath "docker" -ArgumentList $arguments -WorkingDirectory $root `
        -RedirectStandardInput $bundle -NoNewWindow -Wait -PassThru
    $code = $process.ExitCode
} finally {
    Remove-Item $bundle -ErrorAction SilentlyContinue
}
if ($code -eq 0) {
    Write-Host "Built. It goes live within seconds if automatic publishing is on; see the project page." -ForegroundColor Green
} else {
    Write-Host "The build did not succeed (exit code $code). Its log is on the deployment's page." -ForegroundColor Red
}
exit $code
