"""Evidence grounding (SPEC FR-EXT-5; docs/M4-PLAN.md §5.3, §7).

``locate`` finds a quote in a block's ``normalized_text`` in comparison form (FR-NORM-5)
and returns the span of the *real* text. It never creates a span: the result is checked
against ``compare_form`` of the exact substring, and anything else is ``None``.
"""

from __future__ import annotations

import bisect
import unicodedata
from functools import lru_cache

from app.normalization.text import compare_form

_ZWSP = chr(0x200B)


@lru_cache(maxsize=8)  # label search calls locate once per hit on the same block text
def _folded(text: str) -> tuple[str, tuple[int, ...]]:
    """Comparison form of ``text`` with, for each folded character, its source index."""
    out: list[str] = []
    index: list[int] = []
    space = True  # drops leading whitespace and collapses runs
    for i, ch in enumerate(text):
        if ch.isspace():
            if not space:
                out.append(" ")
                index.append(i)
            space = True
            continue
        piece = unicodedata.normalize("NFKC", ch).casefold().replace(_ZWSP, "")
        for c in piece:
            out.append(c)
            index.append(i)
        space = False if piece else space
    return "".join(out), tuple(index)


def locate(quote: str, text: str, start: int = 0) -> tuple[int, int] | None:
    """The span ``(s, e)`` of the first occurrence at or after ``start`` such that
    ``compare_form(text[s:e]) == compare_form(quote)``, or ``None``."""
    target = compare_form(quote)
    if not target:
        return None
    folded, index = _folded(text)
    # compare_form also applies the Latin layout rules (``X-\nX`` folds to ``xx``), which the
    # character-level fold of the text does not; so the quote's own character-level fold is
    # tried too. The final check is unchanged: the span must fold to ``target``.
    for needle in dict.fromkeys((target, _folded(quote)[0].strip())):
        if not needle:
            continue
        pos = folded.find(needle, bisect.bisect_left(index, start))
        while pos != -1:
            s, e = index[pos], index[pos + len(needle) - 1] + 1
            if s >= start and compare_form(text[s:e]) == target:
                return s, e
            pos = folded.find(needle, pos + 1)
    return None
