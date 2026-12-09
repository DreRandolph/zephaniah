#!/usr/bin/env bash
# ==============================================================================
# Zephaniah — One-Command Local Launcher (macOS / Linux)
# Starts both the FastAPI backend (:8420) and React/Vite HUD (:5173).
# Pass `--tauri` to launch the native floating Tauri desktop overlay instead.
# ==============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

USE_TAURI=false
if [[ "${1:-}" == "--tauri" ]]; then
  USE_TAURI=true
fi

echo "==> Checking prerequisites..."
command -v python3 >/dev/null 2>&1 || { echo "Error: python3 (3.11+) is required."; exit 1; }
command -v node >/dev/null 2>&1 || { echo "Error: Node.js (20+) is required."; exit 1; }
command -v npm >/dev/null 2>&1 || { echo "Error: npm is required."; exit 1; }

if [[ ! -f ".env" ]]; then
  echo "==> Creating .env from .env.example..."
  cp .env.example .env
fi

if [[ ! -d ".venv" ]]; then
  echo "==> Creating Python virtual environment (.venv)..."
  python3 -m venv .venv
fi

echo "==> Installing / verifying Python backend dependencies..."
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt

if [[ ! -d "hud/node_modules" ]]; then
  echo "==> Installing HUD frontend dependencies..."
  (cd hud && npm install)
fi

cleanup() {
  echo ""
  echo "==> Shutting down Zephaniah..."
  [[ -n "${BACKEND_PID:-}" ]] && kill "$BACKEND_PID" 2>/dev/null || true
  [[ -n "${HUD_PID:-}" ]] && kill "$HUD_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> Starting Zephaniah FastAPI backend on http://127.0.0.1:8420 ..."
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8420 &
BACKEND_PID=$!

# Wait briefly for backend health
for _ in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8420/api/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.4
done

if [[ "$USE_TAURI" == "true" ]]; then
  echo "==> Launching native Tauri desktop overlay..."
  (cd hud && npx @tauri-apps/cli dev)
else
  echo "==> Starting Zephaniah HUD on http://localhost:5173 ..."
  (cd hud && npm run dev) &
  HUD_PID=$!

  sleep 1.5
  if command -v open >/dev/null 2>&1; then
    open "http://localhost:5173" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "http://localhost:5173" >/dev/null 2>&1 || true
  fi

  echo ""
  echo "Zephaniah is running:"
  echo "  HUD:     http://localhost:5173"
  echo "  Backend: http://127.0.0.1:8420/api/health"
  echo "Press Ctrl+C to stop."
  wait "$BACKEND_PID" "$HUD_PID"
fi
