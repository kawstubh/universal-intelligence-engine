$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$secretFile = Join-Path $repoRoot ".env.neon.local"

if (-not (Test-Path -LiteralPath $secretFile)) {
    throw "Missing .env.neon.local. Add UIE_MEMORY_DATABASE_URL and optionally UIE_DATABASE_URL from your Neon project."
}

$secretLines = Get-Content -LiteralPath $secretFile
$memoryLine = $secretLines | Where-Object { $_ -match '^UIE_MEMORY_DATABASE_URL=' } | Select-Object -First 1
$demoLine = $secretLines | Where-Object { $_ -match '^UIE_DATABASE_URL=' } | Select-Object -First 1

if ($memoryLine) {
    $memoryUrl = $memoryLine.Substring("UIE_MEMORY_DATABASE_URL=".Length).Trim()
} elseif ($demoLine) {
    # Backward-compatible local setup: use the old URL for memory as well.
    $memoryUrl = $demoLine.Substring("UIE_DATABASE_URL=".Length).Trim()
} else {
    throw "UIE_MEMORY_DATABASE_URL is missing from .env.neon.local."
}

if (-not $memoryUrl.StartsWith("postgresql://")) {
    throw "UIE_MEMORY_DATABASE_URL must be a PostgreSQL connection URL."
}

# Set credentials only in this PowerShell process and its child processes.
# Never echo them or pass them on the command line.
$env:UIE_MEMORY_DATABASE_URL = $memoryUrl
if ($demoLine) {
    $demoUrl = $demoLine.Substring("UIE_DATABASE_URL=".Length).Trim()
    if ($demoUrl.StartsWith("postgresql://")) {
        $env:UIE_DATABASE_URL = $demoUrl
    }
}
$env:PYTHONPATH = Join-Path $repoRoot "src"
Set-Location $repoRoot

Write-Host "Starting UIE with PostgreSQL cognitive memory. Connection details are hidden."
python -m uvicorn universal_intelligence_engine.api:app --host 0.0.0.0 --port 8000
