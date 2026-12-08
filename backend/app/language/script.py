"""Deterministic script profile (SPEC FR-LANG-1 stage 1, M3-PLAN §5.1). ISO 15924 codes."""

from __future__ import annotations

import unicodedata
from collections import Counter
from dataclasses import dataclass

SCRIPT_TABLE_VERSION = "saarthi-script/1"
NO_LETTERS = "Zyyy"
UNKNOWN = "Zzzz"
_RANGES: tuple[tuple[str, int, int], ...] = (
    ("Deva", 0x0900, 0x097F),
    ("Deva", 0xA8E0, 0xA8FF),
    ("Beng", 0x0980, 0x09FF),
    ("Guru", 0x0A00, 0x0A7F),
    ("Gujr", 0x0A80, 0x0AFF),
    ("Orya", 0x0B00, 0x0B7F),
    ("Taml", 0x0B80, 0x0BFF),
    ("Telu", 0x0C00, 0x0C7F),
    ("Knda", 0x0C80, 0x0CFF),
    ("Mlym", 0x0D00, 0x0D7F),
    ("Arab", 0x0600, 0x06FF),
    ("Cyrl", 0x0400, 0x04FF),
    ("Grek", 0x0370, 0x03FF),
    ("Hani", 0x4E00, 0x9FFF),
)
_TIE_ORDER = ("Deva", "Gujr", "Latn")


@dataclass(frozen=True)
class Run:
    script: str
    text: str
    letters: int


def script_of(ch: str, previous: str | None = None) -> str | None:
    """ISO 15924 code of a letter (category L or M), or None for any other character."""
    cat = unicodedata.category(ch)[0]
    if cat not in "LM":
        return None
    cp = ord(ch)
    if cat == "M" and 0x0300 <= cp <= 0x036F:
        return previous or UNKNOWN  # inherited combining mark joins the previous letter
    if cat == "L" and (cp < 0x0250 or 0x1E00 <= cp <= 0x1EFF):
        return "Latn"
    for name, lo, hi in _RANGES:
        if lo <= cp <= hi:
            return name
    return UNKNOWN


def runs(text: str) -> list[Run]:
    """Maximal single-script runs; spaces, digits and punctuation join the current run."""
    out: list[Run] = []
    current: str | None = None
    buf: list[str] = []
    letters = 0
    for ch in text:
        s = script_of(ch, current)
        if s and current and s != current:
            out.append(Run(current, "".join(buf), letters))
            buf, letters = [], 0
        if s:
            current = s
            letters += 1
        buf.append(ch)
    if current:
        out.append(Run(current, "".join(buf), letters))
    return out


def dominant(counts: Counter[str]) -> str:
    """The script with the most letters; ties in the order Deva, Gujr, Latn, then by code."""
    if not counts:
        return NO_LETTERS

    def rank(s: str) -> tuple[int, int, str]:
        return (-counts[s], _TIE_ORDER.index(s) if s in _TIE_ORDER else len(_TIE_ORDER), s)

    return min(counts, key=rank)
