"""CER and WER for the OCR evaluation (PR 2.6). Own implementation, no dependency.

Both sides are NFC-normalised and whitespace-folded (runs of whitespace become one
space, ends trimmed) before comparison. Nothing else is normalised: case, punctuation,
digits, matras and ZWJ/ZWNJ all count.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFC", text)).strip()


def edit_distance(a: Sequence[object], b: Sequence[object]) -> int:
    """Levenshtein distance (insert, delete, substitute all cost 1). O(len(a)*len(b))."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        current = [i]
        for j, y in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def char_errors(prediction: str, reference: str) -> tuple[int, int]:
    """(edits, reference characters) after normalisation."""
    pred, ref = normalize(prediction), normalize(reference)
    return edit_distance(pred, ref), len(ref)


def word_errors(prediction: str, reference: str) -> tuple[int, int]:
    """(edits, reference words) over whitespace tokens after normalisation."""
    pred, ref = normalize(prediction).split(), normalize(reference).split()
    return edit_distance(pred, ref), len(ref)


def rate(errors: int, total: int) -> float | None:
    """Error rate; None for an empty reference (undefined, never reported as 0)."""
    return errors / total if total else None
