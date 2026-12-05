<#
.SYNOPSIS
  Run ParkingLagbe locally: backend API (FastAPI) + frontend.

.DESCRIPTION
  1. Creates ./venv and installs requirements.txt (again only when it changes).
  2. Creates backend/.env from backend/.env.example if it is missing.
  3. Checks MySQL is reachable (optionally starts XAMPP's MySQL/MariaDB) and
     creates the database named in DB_NAME if it does not exist.
  4. Optionally loads demo data (seed.py).
  5. Starts the API with auto-reload. The API also serves the frontend, so
     everything is on http://127.0.0.1:8000. With -SeparateFrontend the
     frontend is served by its own static server on port 5500 instead.

  Settings come from backend/.env; environment variables with the same name
  (DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME) take precedence.

.EXAMPLE
  .\run-local.ps1                      # API + frontend on http://127.0.0.1:8000
.EXAMPLE
  .\run-local.ps1 -StartMySql -Seed    # start XAMPP MySQL, load demo data, run
.EXAMPLE
  .\run-local.ps1 -SeparateFrontend    # API on :8000, frontend on :5500

  If scripts are blocked on your machine, run:
    powershell -ExecutionPolicy Bypass -File .\run-local.ps1
#>
param(
  [int]$Port = 8000,
  [int]$FrontendPort = 5500,
  [switch]$SeparateFrontend,
  [switch]$Seed,
  [switch]$StartMySql,
  [string]$XamppDir = "C:\xampp"
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

function Write-Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }

# --- 1. Python virtual environment + dependencies ---------------------------
$Python = Join-Path $Root "venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
  Write-Step "Creating virtual environment (venv)"
  python -m venv venv
  if ($LASTEXITCODE -ne 0) { throw "Could not create venv. Is Python 3 installed and on PATH?" }
}

$stamp = Join-Path $Root "venv\.requirements.sha256"
$reqHash = (Get-FileHash (Join-Path $Root "requirements.txt") -Algorithm SHA256).Hash
if (-not (Test-Path $stamp) -or (Get-Content $stamp -Raw).Trim() -ne $reqHash) {
  Write-Step "Installing Python packages"
  & $Python -m pip install --disable-pip-version-check -q -r requirements.txt
  if ($LASTEXITCODE -ne 0) { throw "pip install failed." }
  Set-Content -Path $stamp -Value $reqHash -Encoding ascii
}

# --- 2. backend/.env ---------------------------------------------------------
$envFile = Join-Path $Root "backend\.env"
if (-not (Test-Path $envFile)) {
  Copy-Item (Join-Path $Root "backend\.env.example") $envFile
  Write-Step "Created backend\.env from the example (edit it if your MySQL login differs)"
}

$settings = @{}
foreach ($line in Get-Content $envFile) {
  if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { $settings[$Matches[1]] = $Matches[2].Trim('"', "'") }
}
foreach ($key in "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME") {
  $value = [Environment]::GetEnvironmentVariable($key)
  if ($null -ne $value) { $settings[$key] = $value }
}
$dbHost = if ($settings.DB_HOST) { $settings.DB_HOST } else { "localhost" }
$dbPort = if ($settings.DB_PORT) { [int]$settings.DB_PORT } else { 3306 }
$dbName = if ($settings.DB_NAME) { $settings.DB_NAME } else { "parkinglagbe" }

# --- 3. MySQL ----------------------------------------------------------------
function Test-Tcp([string]$TargetHost, [int]$TargetPort) {
  $client = New-Object System.Net.Sockets.TcpClient
  try { $client.Connect($TargetHost, $TargetPort); return $true } catch { return $false } finally { $client.Dispose() }
}

if (-not (Test-Tcp $dbHost $dbPort)) {
  $mysqld = Join-Path $XamppDir "mysql\bin\mysqld.exe"
  if ($StartMySql -and (Test-Path $mysqld)) {
    Write-Step "Starting XAMPP MySQL"
    Start-Process -FilePath $mysqld -WorkingDirectory (Split-Path $mysqld) -WindowStyle Hidden `
      -ArgumentList "--defaults-file=`"$(Join-Path $XamppDir 'mysql\bin\my.ini')`"", "--standalone"
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-Tcp $dbHost $dbPort)) {
      if ((Get-Date) -gt $deadline) { throw "MySQL did not start on ${dbHost}:${dbPort} within 30 seconds." }
      Start-Sleep -Milliseconds 500
    }
  } else {
    $hint = if (Test-Path $mysqld) { "Start MySQL in the XAMPP Control Panel, or re-run with -StartMySql." } else { "Start your MySQL server first." }
    throw "MySQL is not reachable on ${dbHost}:${dbPort}. $hint"
  }
}

Write-Step "Making sure database '$dbName' exists"
$env:PL_DB_HOST = $dbHost; $env:PL_DB_PORT = "$dbPort"; $env:PL_DB_NAME = $dbName
$env:PL_DB_USER = $settings.DB_USER; $env:PL_DB_PASSWORD = $settings.DB_PASSWORD
& $Python -c @'
import os, re, sys
import mysql.connector
name = os.environ['PL_DB_NAME']
if not re.fullmatch(r'[A-Za-z0-9_]+', name):
    sys.exit('DB_NAME may only contain letters, digits and _')
conn = mysql.connector.connect(host=os.environ['PL_DB_HOST'], port=int(os.environ['PL_DB_PORT']),
                               user=os.environ.get('PL_DB_USER') or 'root',
                               password=os.environ.get('PL_DB_PASSWORD') or '')
conn.cursor().execute(f'CREATE DATABASE IF NOT EXISTS `{name}`')
conn.close()
'@
if ($LASTEXITCODE -ne 0) { throw "Could not connect to MySQL with the settings in backend\.env." }
Remove-Item Env:PL_DB_HOST, Env:PL_DB_PORT, Env:PL_DB_NAME, Env:PL_DB_USER, Env:PL_DB_PASSWORD -ErrorAction SilentlyContinue

# --- 4. Demo data ------------------------------------------------------------
if ($Seed) {
  Write-Step "Loading demo data"
  & $Python seed.py
  if ($LASTEXITCODE -ne 0) { throw "seed.py failed." }
}

# --- 5. Run --------------------------------------------------------------------
$apiUrl = "http://127.0.0.1:$Port"
$frontendProcess = $null
try {
  if ($SeparateFrontend) {
    $frontendProcess = Start-Process -FilePath $Python -PassThru -NoNewWindow `
      -ArgumentList "-m", "http.server", "$FrontendPort", "--bind", "127.0.0.1", "--directory", "frontend"
    # frontend/core/api.js defaults to the API on :8000; pass ?api= for any other port.
    $query = if ($Port -ne 8000) { "?api=$apiUrl" } else { "" }
    $appUrl = "http://127.0.0.1:$FrontendPort/index.html$query"
  } else {
    $appUrl = "$apiUrl/"
  }

  Write-Host ""
  Write-Host "  App:       $appUrl" -ForegroundColor Green
  Write-Host "  API docs:  $apiUrl/docs" -ForegroundColor Green
  if ($Seed) { Write-Host "  Demo host: host@parkinglagbe.com / Host@12345 (drivers: sign up on the app)" }
  Write-Host "  Press Ctrl+C to stop."
  Write-Host ""

  & $Python -m uvicorn backend.app.main:app --host 127.0.0.1 --port $Port --reload --reload-dir backend
} finally {
  if ($frontendProcess -and -not $frontendProcess.HasExited) { Stop-Process -Id $frontendProcess.Id -Force }
}
