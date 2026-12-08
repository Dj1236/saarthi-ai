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
_HSPACE = "\t \u00a0\u2000-\u200a\u202f\u205f\u3000"
_HSPACE_RUN = re.compile(f"[{_HSPACE}]+")
_EDGE = re.compile(f"^[{_HSPACE}]+|[{_HSPACE}]+$", re.MULTILINE)
_ASCII_PUNCT = "!-/:-@\\[-`{-~"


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


def _latin_or_punct(ch: str) -> bool:
    return is_latin_letter(ch) or re.fullmatch(f"[{_ASCII_PUNCT}]", ch) is not None


@dataclass(frozen=True)
class Normalized:
    text: str
    removed: dict[str, int] = field(default_factory=dict)  # removal class -> count, non-zero only


def _collapse(match: re.Match[str]) -> str:
    run = match.group(0)
    if "\t" in run:
        return "\t"
    return run if len(run) == 1 else " "


def _latin_rules(text: str) -> str:
    if "\n" not in text:
        return text
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        prev = out[-1] if out else ""
        nxt = text[i + 1] if i + 1 < n else ""
        # De-hyphenation: Latin letter, '-', '\n', Latin letter.
        after = text[i + 2] if i + 2 < n else ""
        joinable = prev and after and is_latin_letter(prev) and is_latin_letter(after)
        if ch == "-" and nxt == "\n" and joinable:
            i += 2
            continue
        # Reflow: a single '\n' between Latin letters or ASCII punctuation.
        if ch == "\n" and prev and nxt and _latin_or_punct(prev) and _latin_or_punct(nxt):
            out.append(" ")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def normalize(original: str) -> Normalized:
    text = original.replace("\r\n", "\n").replace("\r", "\n")
    removed: Counter[str] = Counter()
    kept: list[str] = []
    for ch in text:
        cls = removal_class(ch)
        if cls is None:
            kept.append(ch)
        else:
            removed[cls] += 1
    text = unicodedata.normalize("NFC", "".join(kept))
    text = _HSPACE_RUN.sub(_collapse, text)
    text = _EDGE.sub("", text)
    text = _latin_rules(text)
    return Normalized(text=text, removed=dict(sorted(removed.items())))


def compare_form(s: str) -> str:
    """FR-NORM-5 comparison form. Computed at query time only; never stored."""
    folded = unicodedata.normalize("NFKC", normalize(s).text).casefold().replace("\u200b", "")
    return " ".join(folded.split())
