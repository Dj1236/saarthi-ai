"""Text normalisation N(original_text) -> normalized_text (SPEC FR-NORM-1..3, FR-NORM-5).

Deterministic and pure. ``original_text`` is never changed; the caller stores both.
Order (M3-PLAN §4): line endings, removals, NFC, horizontal whitespace, line trim, Latin-only
de-hyphenation and reflow. Removals run *before* NFC so the output is always NFC: deleting a
control character between a base letter and a combining mark can create a newly composable pair.

NFC is canonical equivalence (FR-NORM-2 as amended): U+0958-U+095F come out as base consonant +
nukta U+093C, and combining marks are put in canonical order. Never removed: ZWJ, ZWNJ, ZWSP,
combining marks, danda, digits, punctuation, letters of any script, U+FFFD, private-use characters.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

NORMALIZER_VERSION = "saarthi-norm/1"
UNICODE_VERSION = unicodedata.unidata_version

_BIDI = frozenset(
    "\u200e\u200f\u061c"
    + "".join(map(chr, range(0x202A, 0x202F)))
    + "".join(map(chr, range(0x2066, 0x206A)))
)
_HSPACE_NO_TAB = " \u00a0\u2000-\u200a\u202f\u205f\u3000"
_HSPACE = "\t" + _HSPACE_NO_TAB
_EDGE = re.compile(f"^[{_HSPACE}]+|[{_HSPACE}]+$", re.MULTILINE)


def removal_class(ch: str) -> str | None:
    """The FR-NORM-1 class a character is removed under, or None if it is kept."""
    cp = ord(ch)
    if (cp < 0x20 and ch not in "\t\n") or 0x7F <= cp <= 0x9F:
        return "control"
    if ch == "\u00ad":
        return "soft_hyphen"
    if ch == "\ufeff":
        return "bom"
    if ch in _BIDI:
        return "bidi_control"
    return None


def is_latin_letter(ch: str) -> bool:
    cp = ord(ch)
    return unicodedata.category(ch)[0] == "L" and (cp < 0x0250 or 0x1E00 <= cp <= 0x1EFF)


@dataclass(frozen=True)
class Normalized:
    text: str
    removed: dict[str, int] = field(default_factory=dict)  # removal class -> count, non-zero only


def _class(chars: str) -> str:
    return "[" + "".join(re.escape(c) for c in chars) + "]"


_LATIN_RANGE = [*range(0x0250), *range(0x1E00, 0x1F00)]
_LATIN = "".join(chr(c) for c in _LATIN_RANGE if is_latin_letter(chr(c)))
_L = _class(_LATIN)
_LP = _class(_LATIN + "".join(chr(c) for c in range(0x21, 0x7F) if not chr(c).isalnum()))
# Anchored at the start of a run and possessive, so long runs without a tab stay linear.
_TAB_RUN = re.compile(f"(?<![{_HSPACE}])[{_HSPACE_NO_TAB}]*+\t[{_HSPACE}]*+")
_SPACE_RUN = re.compile(f"[{_HSPACE_NO_TAB}]{{2,}}")  # no tab: runs of 2+ become one space
# Every character removal_class() removes (\t and \n are kept; \r is gone by then).
_REMOVABLE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\ufeff\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
_DEHYPHEN = re.compile(f"(?<={_L})-\n(?={_L})")
_REFLOW = re.compile(f"(?<={_LP})\n(?={_LP})")


def _before_reflow(original: str) -> tuple[str, Counter[str]]:
    text = original.replace("\r\n", "\n").replace("\r", "\n")
    removed = Counter(removal_class(c) or "" for c in _REMOVABLE.findall(text))
    text = unicodedata.normalize("NFC", _REMOVABLE.sub("", text))
    # A run containing a tab becomes one tab; other runs of 2+ become one space; singles stay.
    text = _SPACE_RUN.sub(" ", _TAB_RUN.sub("\t", text))
    text = _EDGE.sub("", text)
    return _DEHYPHEN.sub("", text), removed  # Latin de-hyphenation (FR-NORM-3)


def normalize(original: str) -> Normalized:
    text, removed = _before_reflow(original)
    # Latin only (FR-NORM-3): reflow of a single newline.
    text = _REFLOW.sub(" ", text)
    return Normalized(text=text, removed=dict(sorted(removed.items())))


def soft_breaks(original: str) -> tuple[int, ...]:
    """Offsets in ``normalize(original).text`` where reflow turned a line break into a space.
    Reflow swaps one character for one, so the offsets are exact (M4 extraction line ends)."""
    text, _ = _before_reflow(original)
    return tuple(m.start() for m in _REFLOW.finditer(text))


def compare_form(s: str) -> str:
    """FR-NORM-5 comparison form. Computed at query time only; never stored."""
    folded = unicodedata.normalize("NFKC", normalize(s).text).casefold().replace("\u200b", "")
    return " ".join(folded.split())
