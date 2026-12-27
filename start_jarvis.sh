#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  PYTHON="python3"
fi

if [ "${1:-}" = "--web" ]; then
  echo "Starting JARVIS backend on http://0.0.0.0:${JARVIS_PORT:-8765} (accessible from phones/tablets on LAN)"
  exec "$PYTHON" -m uvicorn backend.main:app --host 0.0.0.0 --port "${JARVIS_PORT:-8765}"
fi

echo "Starting ULTRON Desktop App..."
cd "$ROOT/desktop"
exec npm start
