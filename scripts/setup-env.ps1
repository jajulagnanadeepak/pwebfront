# Creates .env from .env.example with new random secrets. Never overwrites an existing .env.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root ".env"

if (Test-Path $target) {
    Write-Host ".env already exists, so nothing was changed."
    exit 0
}

function New-RandomBytes {
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    return $bytes
}
function New-Hex { return -join (New-RandomBytes | ForEach-Object { $_.ToString("x2") }) }

$values = @{
    PWEB_DB_PASSWORD    = New-Hex
    PWEB_JWT_SECRET     = New-Hex
    PWEB_ENCRYPTION_KEY = [Convert]::ToBase64String([byte[]](New-RandomBytes))
}

$lines = Get-Content (Join-Path $root ".env.example") | ForEach-Object {
    $name = ($_ -split "=", 2)[0]
    if ($values.ContainsKey($name)) { "$name=$($values[$name])" } else { $_ }
}
# UTF-8 without a byte order mark, which Docker Compose would read as part of the first line.
[System.IO.File]::WriteAllText($target, (($lines -join "`n") + "`n"))
Write-Host "Created .env with new secrets. Keep a backup of PWEB_ENCRYPTION_KEY."
