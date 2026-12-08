#!/usr/bin/env bash
# Runs the local dev server (mirroring Vercel's public/ + /api/* routing)
# using the repo-local virtual environment.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="$REPO_ROOT/.venv/bin/python"

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Local virtual environment not found. Running ./scripts/setup.sh first..."
  "$REPO_ROOT/scripts/setup.sh"
fi

# Load optional .env file if present
if [[ -f "$REPO_ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$REPO_ROOT/.env"
  set +a
fi

exec "$PYTHON_BIN" "$REPO_ROOT/dev_server.py"
