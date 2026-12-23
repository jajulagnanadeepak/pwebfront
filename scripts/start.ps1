<#
.SYNOPSIS
    Starts PWeb Deployment on this computer with one command.

.DESCRIPTION
    1. Checks that Docker is installed, and starts Docker Desktop if it is not running.
    2. Creates .env with new secrets the first time (scripts/setup-env.ps1).
    3. Checks that the ports in .env are free, or already held by this stack.
    4. Builds and starts every service with Docker Compose (database migrations run first).
    5. Waits until every service reports healthy, then checks /api/health.
    6. Prints the addresses. -TrustCertificate trusts the local HTTPS authority for your
       Windows user; -Open opens the dashboard.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\start.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -NoBuild -Open
#>
[CmdletBinding()]
param(
    # Start the images built last time instead of rebuilding them.
    [switch]$NoBuild,
    # Trust the local certificate authority (name-constrained to *.localhost) for this user.
    [switch]$TrustCertificate,
    # Open the dashboard in the default browser when everything is up.
    [switch]$Open,
    # How long to wait for Docker and for the services, in seconds.
    [int]$TimeoutSeconds = 900
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Write-Step([string]$text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Write-Ok([string]$text) { Write-Host "    $text" -ForegroundColor Green }
function Write-Note([string]$text) { Write-Host "    $text" -ForegroundColor Yellow }
function Stop-WithError([string]$text) {
    Write-Host ""
    Write-Host "Could not start PWeb Deployment: $text" -ForegroundColor Red
    Write-Host "See docs\TROUBLESHOOTING.md." -ForegroundColor Red
    exit 1
}

# Runs docker without letting its progress output on stderr stop the script.
function Invoke-Docker([string[]]$arguments) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & docker @arguments 2>&1
        return @{ Code = $LASTEXITCODE; Output = ($output | Out-String) }
    } finally {
        $ErrorActionPreference = $previous
    }
}

# 1. Docker
Write-Step "Checking Docker"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-WithError "Docker is not installed. Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
}
$info = Invoke-Docker @("info", "--format", "{{.ServerVersion}}")
if ($info.Code -ne 0) {
    $desktop = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (-not (Test-Path $desktop)) {
        Stop-WithError "the Docker engine is not running, and Docker Desktop was not found at $desktop. Start Docker yourself and try again."
    }
    Write-Note "Docker Desktop is not running. Starting it (this can take a minute)."
    Start-Process -FilePath $desktop | Out-Null
    $deadline = (Get-Date).AddSeconds([Math]::Min($TimeoutSeconds, 300))
    do {
        Start-Sleep -Seconds 3
        $info = Invoke-Docker @("info", "--format", "{{.ServerVersion}}")
    } while ($info.Code -ne 0 -and (Get-Date) -lt $deadline)
    if ($info.Code -ne 0) { Stop-WithError "Docker Desktop did not start within 5 minutes." }
}
Write-Ok "Docker engine $($info.Output.Trim())"
$compose = Invoke-Docker @("compose", "version", "--short")
if ($compose.Code -ne 0) { Stop-WithError "Docker Compose v2 is missing. Update Docker Desktop." }
Write-Ok "Docker Compose $($compose.Output.Trim())"

# 2. Settings
Write-Step "Checking settings"
if (-not (Test-Path (Join-Path $root ".env"))) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "setup-env.ps1")
    if ($LASTEXITCODE -ne 0) { Stop-WithError "scripts\setup-env.ps1 failed." }
} else {
    Write-Ok ".env exists"
}
$settings = @{}
foreach ($line in Get-Content (Join-Path $root ".env")) {
    if ($line -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)$') { $settings[$Matches[1]] = $Matches[2].Trim() }
}
function Get-Setting([string]$name, [string]$default) {
    if ($settings.ContainsKey($name) -and $settings[$name] -ne "") { return $settings[$name] }
    return $default
}
$ports = [ordered]@{
    "dashboard (PWEB_FRONTEND_PORT)"     = [int](Get-Setting "PWEB_FRONTEND_PORT" "3000")
    "API (PWEB_BACKEND_PORT)"            = [int](Get-Setting "PWEB_BACKEND_PORT" "8000")
    "gateway (PWEB_GATEWAY_PORT)"        = [int](Get-Setting "PWEB_GATEWAY_PORT" "8080")
    "database (PWEB_DB_PORT)"            = [int](Get-Setting "PWEB_DB_PORT" "5433")
    "sites over HTTP (PWEB_SITES_HTTP_PORT)"   = [int](Get-Setting "PWEB_SITES_HTTP_PORT" "80")
    "sites over HTTPS (PWEB_SITES_HTTPS_PORT)" = [int](Get-Setting "PWEB_SITES_HTTPS_PORT" "443")
}

# 3. Ports. Docker Desktop holds published ports in its own processes, so a port held by
# Docker is this stack's (or another container's, which Compose then reports).
Write-Step "Checking ports"
$dockerProcesses = @("com.docker.backend", "com.docker.proxy", "vpnkit", "wslrelay", "docker-proxy", "Docker Desktop")
$busy = @()
foreach ($entry in $ports.GetEnumerator()) {
    $listeners = Get-NetTCPConnection -LocalPort $entry.Value -State Listen -ErrorAction SilentlyContinue
    foreach ($listener in $listeners) {
        $process = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
        $name = if ($process) { $process.ProcessName } else { "process $($listener.OwningProcess)" }
        if ($dockerProcesses -notcontains $name) {
            $busy += "port $($entry.Value) for the $($entry.Key) is used by $name"
        }
    }
}
$busy = $busy | Select-Object -Unique
if ($busy.Count -gt 0) {
    $busy | ForEach-Object { Write-Note $_ }
    Stop-WithError "choose free ports in .env (and update PWEB_ALLOWED_ORIGINS and PWEB_PUBLIC_URL to match), then run this again."
}
Write-Ok "Ports are free or already held by Docker"

# 4. Start
$arguments = @("compose", "up", "--detach")
if (-not $NoBuild) { $arguments += "--build" }
Write-Step ("Starting the services" + $(if ($NoBuild) { "" } else { " (building images; the first time takes several minutes)" }))
$result = Invoke-Docker $arguments
if ($result.Code -ne 0) {
    # Two services share the backend image, and parallel builds occasionally race on its tag.
    Write-Note "docker compose failed once; trying again."
    $result = Invoke-Docker $arguments
    if ($result.Code -ne 0) {
        Write-Host $result.Output
        Stop-WithError "docker compose up failed. Its output is above."
    }
}

# 5. Wait for health
Write-Step "Waiting for every service to be healthy"
$expected = @("postgres", "backend", "worker", "hosting", "frontend", "sites", "gateway")
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$last = ""
while ($true) {
    $listing = Invoke-Docker @("compose", "ps", "--all", "--format", "json")
    $rows = @()
    $text = $listing.Output.Trim()
    if ($text.StartsWith("[")) {
        $rows = $text | ConvertFrom-Json
    } else {
        $rows = $text -split "`n" | Where-Object { $_.Trim().StartsWith("{") } | ForEach-Object { $_ | ConvertFrom-Json }
    }
    $states = @{}
    foreach ($row in $rows) { $states[$row.Service] = $row }
    $migrate = $states["migrate"]
    if ($migrate -and $migrate.State -eq "exited" -and $migrate.ExitCode -ne 0) {
        Write-Host (Invoke-Docker @("compose", "logs", "--no-color", "--tail", "40", "migrate")).Output
        Stop-WithError "the database migration failed. Its log is above."
    }
    $waiting = @()
    foreach ($service in $expected) {
        $row = $states[$service]
        if (-not $row) { $waiting += "$service (not created)"; continue }
        if ($row.State -ne "running") { $waiting += "$service ($($row.State))"; continue }
        if ($row.Health -and $row.Health -ne "healthy") { $waiting += "$service ($($row.Health))" }
    }
    if ($waiting.Count -eq 0) { break }
    $now = "Waiting for: " + ($waiting -join ", ")
    if ($now -ne $last) { Write-Host "    $now"; $last = $now }
    if ((Get-Date) -gt $deadline) {
        Stop-WithError "services were not healthy after $TimeoutSeconds seconds: $($waiting -join ', '). Run: docker compose logs <service>"
    }
    Start-Sleep -Seconds 3
}
Write-Ok "All services are healthy"

$frontendPort = $ports["dashboard (PWEB_FRONTEND_PORT)"]
$dashboard = "http://localhost:$frontendPort"
try {
    $health = Invoke-RestMethod -Uri "$dashboard/api/health" -TimeoutSec 15
    Write-Ok "Platform health: $($health.status)"
    foreach ($check in $health.checks) {
        $line = "  {0,-14} {1}" -f $check.name, $check.status
        if ($check.status -eq "ok") { Write-Ok $line } else { Write-Note $line }
    }
} catch {
    Write-Note "Could not read $dashboard/api/health yet: $($_.Exception.Message)"
}

# 6. HTTPS for *.localhost
if ($TrustCertificate) {
    Write-Step "Trusting the local certificate authority for your Windows user"
    $certificate = Join-Path $env:TEMP "pweb-local-ca.crt"
    $copy = Invoke-Docker @("compose", "cp", "hosting:/var/lib/pweb/ca/ca.crt", $certificate)
    if ($copy.Code -ne 0) {
        Write-Note "Could not copy the certificate: $($copy.Output.Trim())"
    } else {
        Import-Certificate -FilePath $certificate -CertStoreLocation Cert:\CurrentUser\Root | Out-Null
        Write-Ok "Trusted. It can only vouch for localhost names (an X.509 name constraint)."
    }
}

$httpPort = $ports["sites over HTTP (PWEB_SITES_HTTP_PORT)"]
$httpsPort = $ports["sites over HTTPS (PWEB_SITES_HTTPS_PORT)"]
$httpSuffix = if ($httpPort -eq 80) { "" } else { ":$httpPort" }
$httpsSuffix = if ($httpsPort -eq 443) { "" } else { ":$httpsPort" }
$domain = Get-Setting "PWEB_SITES_DOMAIN" "localhost"
Write-Host ""
Write-Host "PWeb Deployment is running." -ForegroundColor Green
Write-Host "  Dashboard        $dashboard   (the first account you create is the administrator)"
Write-Host "  Through gateway  http://localhost:$($ports['gateway (PWEB_GATEWAY_PORT)'])"
Write-Host "  API reference    http://localhost:$($ports['API (PWEB_BACKEND_PORT)'])/api/docs"
Write-Host "  Deployed sites   https://<project>.$domain$httpsSuffix  and  http://<project>.$domain$httpSuffix"
Write-Host "  Stop             powershell -File scripts\stop.ps1   (keeps your data)"
Write-Host "  Logs             docker compose logs -f backend worker hosting"
if ($Open) { Start-Process $dashboard }
