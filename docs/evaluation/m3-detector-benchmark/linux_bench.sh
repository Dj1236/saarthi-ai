#!/bin/sh
# Linux resource gate for the M3 detector (M3-PLAN §9). Disposable: run inside a throwaway
# container or CI runner, never in the project environment. Needs network access to PyPI.
#   docker run --rm -v "$PWD":/bench:ro -v "$OUT":/out python:3.12-slim sh /bench/linux_bench.sh
# Writes /out/linux-<arch>-wheels.txt and /out/linux-<arch>.json.
set -eu
ARCH=$(uname -m)
OUT=${OUT_DIR:-/out}
W=$(mktemp -d); V=$(mktemp -d)/venv
python -m venv "$V"
"$V/bin/pip" -q install --upgrade pip==25.3 >/dev/null
SITE=$("$V/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
BEFORE=$(du -sk "$SITE" | cut -f1)
"$V/bin/pip" -q download --only-binary=:all: -d "$W" py3langid==0.4.0 numpy==2.5.5
{
  echo "arch $ARCH; wheels resolved for this platform (with dependencies):"
  for f in "$W"/*.whl; do
    echo "  $(basename "$f")  $(wc -c < "$f") bytes  sha256 $(sha256sum "$f" | cut -d' ' -f1)"
  done
} > "$OUT/linux-$ARCH-wheels.txt"
"$V/bin/pip" -q install --no-index --find-links "$W" py3langid==0.4.0 numpy==2.5.5
AFTER=$(du -sk "$SITE" | cut -f1)
echo "installed footprint (site-packages delta): $((AFTER - BEFORE)) KiB" >> "$OUT/linux-$ARCH-wheels.txt"
"$V/bin/pip" list --format=freeze >> "$OUT/linux-$ARCH-wheels.txt"
cat "$OUT/linux-$ARCH-wheels.txt"
"$V/bin/python" -I /bench/linux_bench.py /bench "$OUT/linux-$ARCH.json"
