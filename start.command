#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "Error: 'uv' is not installed or not in PATH."
  echo "Install uv first: https://docs.astral.sh/uv/getting-started/installation/"
  read -r -p "Press Enter to exit..."
  exit 1
fi

if [ ! -f "frontend/dist/index.html" ]; then
  echo "Frontend build not found at frontend/dist/index.html. Building..."
  (cd frontend && npm run build)
fi

URL="http://127.0.0.1:8000"
echo "Starting Douyin -> Thai Shorts Studio at ${URL} ..."
(sleep 2 && open "${URL}") &

exec uv run uvicorn backend.api.app:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend
