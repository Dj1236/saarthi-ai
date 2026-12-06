#!/usr/bin/env bash
# Runs the API (127.0.0.1:8000) and the UI (127.0.0.1:5173) together; Ctrl-C stops both.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
trap 'kill 0' EXIT INT TERM

(cd "$ROOT/backend" && uv run python -m app) &
(cd "$ROOT/frontend" && npm run dev) &
wait
