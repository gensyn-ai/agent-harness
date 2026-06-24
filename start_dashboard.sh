#!/usr/bin/env bash
#
# Start the Delphi agent dashboard (web UI + API) with one command
set -euo pipefail

# Always run from the folder this script lives in (the repo root).
cd "$(dirname "$0")"

PORT="${PORT:-8000}"
DB="${DB:-data/batch.db}"
URL="http://127.0.0.1:${PORT}"

echo "==> Delphi agent dashboard"

# 1) Python side (the harness + the dashboard's FastAPI/uvicorn extra).
if ! command -v uv >/dev/null 2>&1; then
  echo "ERROR: 'uv' is not installed." >&2
  echo "       Install it from https://docs.astral.sh/uv/ then run this again." >&2
  exit 1
fi
echo "==> Installing Python dependencies…"
uv sync --extra dashboard

# 2) Web UI — build it the first time (needs Node.js >= 22). Skipped on later runs.
if [ ! -f services/dashboard-ui/dist/index.html ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "==> Building the web UI (one-time, ~30s)…"
    ( cd services/dashboard-ui && npm install && npm run build )
  else
    echo "WARNING: Node.js/npm not found — the visual UI can't be built." >&2
    echo "         The API will still run at ${URL}/api, but install Node >= 22 for the UI." >&2
  fi
fi

# 3) Load secrets from .env if present (lets the dashboard start the sidecar and
#    launch agents). Each process only reads the variables it needs.
ENVFLAG=()
if [ -f .env ]; then
  ENVFLAG=(--env-file .env)
fi

# 4) Open the browser once the server is up (best-effort — ignored if unavailable).
(
  sleep 2
  if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 || true
  elif command -v open >/dev/null 2>&1; then open "$URL" >/dev/null 2>&1 || true
  fi
) &

echo ""
echo "==> Dashboard starting at:  ${URL}"
echo "    (your browser should open automatically — press Ctrl+C here to stop)"
echo ""
exec uv run "${ENVFLAG[@]}" --extra dashboard harness dashboard --db "$DB" --port "$PORT"
