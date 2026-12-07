"""Native-text reliability heuristic (SPEC FR-PAR-2).

Legacy Indic fonts often extract as ``(cid:N)`` tokens, private-use-area code points or
U+FFFD. The score is the share of characters that are none of those; 1.0 is clean.
"""

from __future__ import annotations

import re

CID = re.compile(r"\(cid:\d+\)")
MIN_NATIVE_CHARS = 20
MIN_QUALITY = 0.8


def _is_bad(ch: str) -> bool:
    cp = ord(ch)
    return ch == "�" or 0xE000 <= cp <= 0xF8FF or cp >= 0xF0000


def text_quality(text: str) -> float | None:
    """Return None when there is no non-space text to judge."""
    cid_chars = sum(len(m) for m in CID.findall(text))
    rest = CID.sub("", text)
    total = len("".join(text.split()))
    if total == 0:
        return None
    bad = cid_chars + sum(_is_bad(c) for c in rest if not c.isspace())
    return round(1 - bad / total, 4)


def needs_ocr(text: str, has_images: bool) -> bool:
    chars = len("".join(text.split()))
    if chars < MIN_NATIVE_CHARS and has_images:
        return True
    quality = text_quality(text)
    return quality is not None and quality < MIN_QUALITY
