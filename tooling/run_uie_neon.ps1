$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$secretFile = Join-Path $repoRoot ".env.neon.local"

if (-not (Test-Path -LiteralPath $secretFile)) {
    throw "Missing .env.neon.local. Create it with UIE_DATABASE_URL from your Neon project."
}

$databaseLine = Get-Content -LiteralPath $secretFile |
    Where-Object { $_ -match '^UIE_DATABASE_URL=' } |
    Select-Object -First 1

if (-not $databaseLine) {
    throw "UIE_DATABASE_URL is missing from .env.neon.local."
}

$databaseUrl = $databaseLine.Substring("UIE_DATABASE_URL=".Length).Trim()
if (-not $databaseUrl.StartsWith("postgresql://")) {
    throw "UIE_DATABASE_URL must be a PostgreSQL connection URL."
}

# Set the variable only in this PowerShell process and its child processes.
# Never echo it or pass it on the command line.
$env:UIE_DATABASE_URL = $databaseUrl
$env:PYTHONPATH = Join-Path $repoRoot "src"
Set-Location $repoRoot

Write-Host "Starting UIE with PostgreSQL memory. Connection details are hidden."
python -m uvicorn universal_intelligence_engine.api:app --host 0.0.0.0 --port 8000
