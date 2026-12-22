<#
.SYNOPSIS
Starts the RefactorIt service on this computer only (127.0.0.1), independent of any app (#288).

.DESCRIPTION
The service gets its own virtual environment in the repository (.venv-tool, not committed), so its packages are
found whichever shell or app starts the script. It runs until Ctrl+C or until this window is closed.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File tool\run.ps1
.EXAMPLE
powershell -ExecutionPolicy Bypass -File tool\run.ps1 -Engine fake -Port 8001
#>
param(
    [ValidateSet("real", "fake")] [string] $Engine = "real",  # fake: made-up results, no Claude call, no quota
    [int] $Port = 8000,
    [string] $Data = "",      # jobs, submissions and the cache; default .work\tool (not committed)
    [string] $EnvFile = ""    # the Max token file; default .env in the repository (not committed, never printed)
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
if (-not $Data) { $Data = Join-Path $repo ".work\tool" }
if (-not $EnvFile) { $EnvFile = Join-Path $repo ".env" }

# 1. Python and the service's packages, in the repository's own virtual environment
$venv = Join-Path $repo ".venv-tool"
$python = Join-Path $venv "Scripts\python.exe"
$requirements = Join-Path $PSScriptRoot "server\requirements.txt"
$stamp = Join-Path $venv "requirements.installed"
if (-not (Test-Path $python)) {
    Write-Host "Creating the virtual environment $venv (once) ..."
    if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv $venv }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { & python -m venv $venv }
    else { throw "Python 3.12+ was not found (py or python). Install it from python.org." }
    if ($LASTEXITCODE -ne 0) { throw "Could not create the virtual environment." }
}
if (-not (Test-Path $stamp) -or (Get-Content $stamp -Raw) -ne (Get-Content $requirements -Raw)) {
    Write-Host "Installing the service's packages (once; needs the internet) ..."
    & $python -m pip install --disable-pip-version-check --quiet -r $requirements
    if ($LASTEXITCODE -ne 0) { throw "pip could not install $requirements." }
    Copy-Item $requirements $stamp
}

# 2. What the real engine needs; only warnings, so the screens can still be opened
if ($Engine -eq "real") {
    if (-not (Test-Path $EnvFile)) { Write-Warning "Token file not found: $EnvFile (jobs will fail without it)." }
    $null = & docker info --format "{{.ServerVersion}}" 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Warning "Docker is not running: start Docker Desktop before starting a job." }
}

# 3. The port must be free; the service listens on this computer only, never on 0.0.0.0
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use (is the service already running?). Use -Port to choose another."
}

$env:TOOL_ENGINE = $Engine
$env:TOOL_ENV_FILE = $EnvFile
$env:TOOL_DATA = $Data
$env:PYTHONUNBUFFERED = "1"
Write-Host ""
Write-Host "RefactorIt: http://127.0.0.1:$Port   (engine: $Engine, data: $Data)"
Write-Host "Stop with Ctrl+C or by closing this window."
Write-Host ""
& $python -m uvicorn tool.server.app:app --host 127.0.0.1 --port $Port
