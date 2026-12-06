#!/usr/bin/env bash
# Reproducible local setup from a fresh clone. Safe to re-run.
# Installs only from lockfiles; downloads no models.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WITH_BROWSERS=0
[[ "${1:-}" == "--with-browsers" ]] && WITH_BROWSERS=1

fail() { echo "error: $*" >&2; exit 1; }
warn() { echo "warning: $*" >&2; }

command -v uv >/dev/null || fail "uv is required: https://docs.astral.sh/uv/"
command -v node >/dev/null || fail "Node.js >= 24 is required"
node_major="$(node -p 'process.versions.node.split(".")[0]')"
(( node_major >= 24 )) || fail "Node.js >= 24 required (found $(node --version))"

if command -v tesseract >/dev/null; then
  langs="$(tesseract --list-langs 2>/dev/null | tail -n +2 | tr '\n' ' ')"
  for lang in eng hin guj; do
    [[ " $langs " == *" $lang "* ]] || warn "Tesseract language '$lang' missing (macOS: brew install tesseract-lang)"
  done
else
  warn "Tesseract not found: OCR will report 'unavailable' (macOS: brew install tesseract tesseract-lang)"
fi

echo "==> backend: installing locked dependencies"
(cd "$ROOT/backend" && uv sync --locked)

echo "==> backend: applying database migrations"
(cd "$ROOT/backend" && uv run alembic upgrade head)

echo "==> frontend: installing locked dependencies"
(cd "$ROOT/frontend" && npm ci)

if (( WITH_BROWSERS )); then
  echo "==> frontend: installing Playwright Chromium (~150 MB)"
  (cd "$ROOT/frontend" && npx playwright install chromium)
fi

echo
echo "Setup complete. Start both servers with: scripts/dev.sh"
