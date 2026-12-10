#!/usr/bin/env bash
# Local mirror of the 5 CI jobs (.github/workflows/ci.yml), run in a FRESH CLONE of one commit.
# Used only while GitHub Actions could not start jobs (account billing, 2026-12-10); the owner
# approved merging the remaining M4 PRs on these gates. Differences from CI, stated honestly:
# macOS, not Ubuntu (RLIMIT_AS tests skip on macOS); Tesseract is installed here, so the
# fresh-setup check asserts a migrated DB and a truthful OCR state instead of "unavailable".
# Usage: scripts/local_ci.sh <commit> > log 2>&1
set -uo pipefail
REF=${1:?commit}
SRC=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d -t saarthi-local-ci)
trap 'rm -rf "$WORK"' EXIT
FAILED=()
job() { local name=$1; shift; echo "=== $name"; if "$@"; then echo "=== $name: PASS"; else echo "=== $name: FAIL"; FAILED+=("$name"); fi; }

git clone -q "$SRC" "$WORK/repo" && cd "$WORK/repo" && git checkout -q "$REF" || exit 2
echo "commit $(git rev-parse HEAD) on $(uname -srm)"
mkdir -p data/fonts && cp -R "$SRC"/data/fonts/. data/fonts/ 2>/dev/null || true

job fresh-setup bash -c 'scripts/setup.sh && (cd backend && SAARTHI_PORT=8099 uv run python -m app > ../api.log 2>&1 &) &&
  for _ in $(seq 1 30); do curl -sf http://127.0.0.1:8099/api/health > health.json && break; sleep 1; done;
  pkill -f "SAARTHI_PORT=8099" ; lsof -ti tcp:8099 | xargs kill 2>/dev/null;
  python3 -c "import json; h=json.load(open(\"health.json\")); assert h[\"database\"][\"status\"]==\"ok\", h; assert h[\"ocr\"][\"status\"] in (\"available\",\"unavailable\"), h; print(\"health ok\", h[\"ocr\"][\"status\"])"'
job backend bash -c 'cd backend && uv sync --locked -q && uv run ruff check . && uv run ruff format --check . &&
  uv run mypy && uv run pytest --cov -q && uv run python ../scripts/measure_detector.py --check &&
  uv run python ../scripts/measure_rss.py --runs 1 --check && uv run pip-audit'
job frontend bash -c 'cd frontend && npm ci --silent && npm run lint && npm run typecheck && npm test && npm run build && npm audit --audit-level=high'
job e2e bash -c 'cd frontend && npm run gen:api && git diff --exit-code -- src/api/schema.d.ts && npm run test:e2e'
job licences uv run --project backend python scripts/licenses.py --check

echo "LOCAL CI $( [ ${#FAILED[@]} -eq 0 ] && echo PASSED || echo "FAILED: ${FAILED[*]}" ) for $REF"
[ ${#FAILED[@]} -eq 0 ]
