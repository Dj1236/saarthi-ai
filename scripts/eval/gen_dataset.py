"""Step 2 of the OCR evaluation dataset (PR 2.6). Every output is SYNTHETIC.

From each ``<id>.native.pdf`` written by ``gen_pdfs.mjs`` it writes:

- ``<id>.scan-clean.pdf``: image-only PDF, page rasterised at 300 DPI (grayscale).
- ``<id>.scan-degraded.pdf``: image-only PDF at 150 DPI, rotated by a seeded angle in
  [-1.5, 1.5] degrees, Gaussian blur (radius 0.8) and seeded uniform noise (8% blend).
- ``<id>.png``: the 300 DPI raster, lossless.
- ``<id>.jpg``: the 300 DPI raster as JPEG quality 70.
- ``<id>.truth.json``: the exact lines inserted into the HTML (the ground truth).
- ``MANIFEST.json``: SHA-256 of every file, to check byte-identical regeneration.

Run from the repo root (backend environment, no extra dependencies):
    uv run --project backend python scripts/eval/gen_dataset.py [dir]
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
import time
from pathlib import Path

import pypdfium2 as pdfium  # type: ignore[import-untyped]
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
SEED = 20260307
FIXED_DATE = time.gmtime(1_767_225_600)  # 2026-01-01T00:00:00Z, so reruns are identical


def render(pdf: Path, dpi: int) -> Image.Image:
    doc = pdfium.PdfDocument(str(pdf))
    try:
        image: Image.Image = doc[0].render(scale=dpi / 72, grayscale=True).to_pil().convert("L")
    finally:
        doc.close()
    return image


def degrade(image: Image.Image, rng: random.Random) -> Image.Image:
    angle = rng.uniform(-1.5, 1.5)
    out = image.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
    out = out.filter(ImageFilter.GaussianBlur(0.8))
    noise = Image.frombytes("L", out.size, rng.randbytes(out.width * out.height))
    return Image.blend(out, noise, 0.08)


def save_pdf(image: Image.Image, path: Path, dpi: int) -> None:
    image.save(path, "PDF", resolution=dpi, creationDate=FIXED_DATE, modDate=FIXED_DATE)


def main(out: Path) -> None:
    spec = json.loads((ROOT / "scripts/eval/documents.json").read_text(encoding="utf-8"))
    for doc in spec["documents"]:
        native = out / f"{doc['id']}.native.pdf"
        if not native.is_file():
            sys.exit(f"missing {native}; run gen_pdfs.mjs first")
        rng = random.Random(f"{SEED}:{doc['id']}")  # noqa: S311 - reproducible noise, not crypto
        clean = render(native, 300)
        clean.save(out / f"{doc['id']}.png", "PNG")
        clean.save(out / f"{doc['id']}.jpg", "JPEG", quality=70)
        save_pdf(clean, out / f"{doc['id']}.scan-clean.pdf", 300)
        save_pdf(degrade(render(native, 150), rng), out / f"{doc['id']}.scan-degraded.pdf", 150)
        truth = {
            "id": doc["id"],
            "synthetic": True,
            "language": doc["language"],
            "doc_type": doc["doc_type"],
            "lines": doc["lines"],
        }
        (out / f"{doc['id']}.truth.json").write_text(
            json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    manifest = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(out.iterdir())
        if p.is_file() and p.name != "MANIFEST.json"
    }
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"wrote {len(manifest)} files to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data/evaluation/ocr")
