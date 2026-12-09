# ==============================================================================
# Zephaniah — One-Command Local Launcher (Windows PowerShell)
# Usage: .\start.ps1          (browser HUD at http://localhost:5173)
#        .\start.ps1 -Tauri   (native Tauri desktop overlay)
# ==============================================================================
param(
    [switch]$Tauri
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RootDir

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3.11+ is required and must be on PATH."
    exit 1
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Error "Node.js 20+ (with npm) is required and must be on PATH."
    exit 1
}

if (-not (Test-Path ".env")) {
    Write-Host "==> Creating .env from .env.example..."
    Copy-Item ".env.example" ".env"
}

if (-not (Test-Path ".venv")) {
    Write-Host "==> Creating Python virtual environment (.venv)..."
    python -m venv .venv
}

Write-Host "==> Installing / verifying Python backend dependencies..."
& .\.venv\Scripts\python.exe -m pip install --quiet --upgrade pip
& .\.venv\Scripts\pip.exe install --quiet -r requirements.txt

if (-not (Test-Path "hud\node_modules")) {
    Write-Host "==> Installing HUD frontend dependencies..."
    Push-Location hud
    npm install
    Pop-Location
}

Write-Host "==> Starting Zephaniah FastAPI backend on http://127.0.0.1:8420 ..."
$backend = Start-Process -FilePath "$RootDir\.venv\Scripts\uvicorn.exe" `
    -ArgumentList "backend.main:app", "--host", "127.0.0.1", "--port", "8420" `
    -PassThru -NoNewWindow

try {
    Start-Sleep -Seconds 2
    if ($Tauri) {
        Write-Host "==> Launching native Tauri desktop overlay..."
        Push-Location hud
        npx @tauri-apps/cli dev
        Pop-Location
    } else {
        Write-Host "==> Starting Zephaniah HUD on http://localhost:5173 ..."
        Start-Process "http://localhost:5173"
        Push-Location hud
        npm run dev
        Pop-Location
    }
} finally {
    Write-Host "`n==> Shutting down Zephaniah backend..."
    if ($backend -and -not $backend.HasExited) {
        Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    }
}
