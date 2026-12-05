#!/usr/bin/env bash
# Run ParkingLagbe locally (macOS / Linux / Git Bash): backend API + frontend.
#
#   ./run-local.sh                  API + frontend on http://127.0.0.1:8000
#   ./run-local.sh --seed           load demo data first
#   ./run-local.sh --separate       API on :8000, frontend on its own server on :5500
#
# Settings come from backend/.env (created from backend/.env.example on first run).
# MySQL must already be running. Windows users: prefer run-local.ps1.
set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5500}"
SEED=0
SEPARATE=0
for arg in "$@"; do
  case "$arg" in
    --seed) SEED=1 ;;
    --separate) SEPARATE=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

step() { printf '\033[36m==> %s\033[0m\n' "$1"; }

# 1. Virtual environment + dependencies
if [ -x venv/Scripts/python.exe ]; then PY=venv/Scripts/python.exe; else PY=venv/bin/python; fi
if [ ! -x "$PY" ]; then
  step "Creating virtual environment (venv)"
  python3 -m venv venv 2>/dev/null || python -m venv venv
  if [ -x venv/Scripts/python.exe ]; then PY=venv/Scripts/python.exe; else PY=venv/bin/python; fi
fi
REQ_HASH="$("$PY" -c "import hashlib;print(hashlib.sha256(open('requirements.txt','rb').read()).hexdigest().upper())")"
if [ "$(cat venv/.requirements.sha256 2>/dev/null | tr -d '[:space:]')" != "$REQ_HASH" ]; then
  step "Installing Python packages"
  "$PY" -m pip install --disable-pip-version-check -q -r requirements.txt
  echo "$REQ_HASH" > venv/.requirements.sha256
fi

# 2. backend/.env
if [ ! -f backend/.env ]; then
  cp backend/.env.example backend/.env
  step "Created backend/.env from the example (edit it if your MySQL login differs)"
fi

# 3. Database exists?
step "Checking MySQL and creating the database if needed"
"$PY" - <<'PYCODE'
import os, re, sys
from dotenv import load_dotenv
import mysql.connector
load_dotenv("backend/.env")
name = os.getenv("DB_NAME", "parkinglagbe")
if not re.fullmatch(r"[A-Za-z0-9_]+", name):
    sys.exit("DB_NAME may only contain letters, digits and _")
host, port = os.getenv("DB_HOST", "localhost"), int(os.getenv("DB_PORT", "3306"))
try:
    conn = mysql.connector.connect(host=host, port=port, user=os.getenv("DB_USER", "root"),
                                   password=os.getenv("DB_PASSWORD", ""))
except mysql.connector.Error as exc:
    sys.exit(f"MySQL is not reachable on {host}:{port}: {exc}. Start MySQL and check backend/.env.")
conn.cursor().execute(f"CREATE DATABASE IF NOT EXISTS `{name}`")
conn.close()
PYCODE

# 4. Demo data
if [ "$SEED" = 1 ]; then step "Loading demo data"; "$PY" seed.py; fi

# 5. Run
API_URL="http://127.0.0.1:$PORT"
APP_URL="$API_URL/"
if [ "$SEPARATE" = 1 ]; then
  "$PY" -m http.server "$FRONTEND_PORT" --bind 127.0.0.1 --directory frontend >/dev/null 2>&1 &
  FRONTEND_PID=$!
  trap 'kill "$FRONTEND_PID" 2>/dev/null || true' EXIT
  APP_URL="http://127.0.0.1:$FRONTEND_PORT/index.html"
  # frontend/core/api.js defaults to the API on :8000; pass ?api= for any other port.
  [ "$PORT" != 8000 ] && APP_URL="$APP_URL?api=$API_URL"
fi

echo
printf '  App:       \033[32m%s\033[0m\n' "$APP_URL"
printf '  API docs:  \033[32m%s/docs\033[0m\n' "$API_URL"
[ "$SEED" = 1 ] && echo "  Demo host: host@parkinglagbe.com / Host@12345 (drivers: sign up on the app)"
echo "  Press Ctrl+C to stop."
echo

"$PY" -m uvicorn backend.app.main:app --host 127.0.0.1 --port "$PORT" --reload --reload-dir backend
