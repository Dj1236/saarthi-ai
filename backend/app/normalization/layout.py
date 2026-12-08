"""Repeated header/footer detection (SPEC FR-NORM-4).

A line repeated at the same position on at least 60% of a PDF's pages (3 or more pages) is
tagged ``header`` (top band) or ``footer`` (bottom band). Blocks are tagged, never deleted.
Pure: returns the tags; the caller applies them, and only to PDFs.

Two occurrences are "the same line" when their comparison form matches with every decimal
digit masked, so running page numbers ("Page 3 of 10", "पृष्ठ ३") still repeat. "Same
position" means the block's vertical centre is within ``POSITION_TOLERANCE`` of the page
height from the median centre of that line, inside the top or bottom ``BAND`` of the page.
"""

from __future__ import annotations

import math
import statistics
import unicodedata
from collections import defaultdict

from app.domain import ParsedPage
from app.enums import BlockType
from app.normalization.text import compare_form

MIN_PAGES = 3
MIN_PAGE_SHARE = 0.6
BAND = 0.2
POSITION_TOLERANCE = 0.02


def _key(text: str) -> str:
    return "".join("#" if unicodedata.category(c) == "Nd" else c for c in compare_form(text))


def find_headers_footers(pages: list[ParsedPage]) -> dict[tuple[int, int], BlockType]:
    """-> {(page index, block index): HEADER | FOOTER} for the repeated blocks."""
    if len(pages) < MIN_PAGES:
        return {}
    needed = math.ceil(MIN_PAGE_SHARE * len(pages))
    seen: dict[tuple[BlockType, str], list[tuple[int, int, float]]] = defaultdict(list)
    for p, page in enumerate(pages):
        if not page.height or page.height <= 0:
            continue
        for b, block in enumerate(page.blocks):
            if block.bbox is None:
                continue
            key = _key(block.original_text)
            if not key.strip("#"):
                continue  # empty, or digits only: too weak to call repeated
            centre = (block.bbox[1] + block.bbox[3]) / 2 / page.height
            if centre <= BAND:
                seen[(BlockType.HEADER, key)].append((p, b, centre))
            elif centre >= 1 - BAND:
                seen[(BlockType.FOOTER, key)].append((p, b, centre))
    tags: dict[tuple[int, int], BlockType] = {}
    for (kind, _), hits in seen.items():
        median = statistics.median(c for _, _, c in hits)
        close = [(p, b) for p, b, c in hits if abs(c - median) <= POSITION_TOLERANCE]
        if len({p for p, _ in close}) >= needed:
            for pb in close:
                tags[pb] = kind
    return tags
