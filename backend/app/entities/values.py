"""Typed parsing shared by entities and extraction (SPEC FR-ENT-1, FR-EXT-4).

Indic digits are converted for parsing only; stored text is never changed. Numeric dates
are read day first (DD/MM/YYYY), the Indian convention; YYYY-MM-DD is also accepted.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from decimal import Decimal, InvalidOperation

_MONTHS_RAW = {
    1: ("january", "jan", "जनवरी", "જાન્યુઆરી"),
    2: ("february", "feb", "फ़रवरी", "फरवरी", "ફેબ્રુઆરી"),
    3: ("march", "mar", "मार्च", "માર્ચ"),
    4: ("april", "apr", "अप्रैल", "એપ્રિલ"),
    5: ("may", "मई", "મે"),
    6: ("june", "jun", "जून", "જૂન"),
    7: ("july", "jul", "जुलाई", "જુલાઈ"),
    8: ("august", "aug", "अगस्त", "ઑગસ્ટ", "ઓગસ્ટ"),
    9: ("september", "sep", "sept", "सितंबर", "सितम्बर", "સપ્ટેમ્બર"),
    10: ("october", "oct", "अक्टूबर", "अक्तूबर", "ઑક્ટોબર", "ઓક્ટોબર"),
    11: ("november", "nov", "नवंबर", "नवम्बर", "નવેમ્બર"),
    12: ("december", "dec", "दिसंबर", "दिसम्बर", "ડિસેમ્બર"),
}
# Stored text is NFC, so the table is too (फ़ is a composition exclusion: फ + nukta).
MONTHS = {unicodedata.normalize("NFC", n): m for m, names in _MONTHS_RAW.items() for n in names}
MONTH_NAMES = "|".join(sorted((re.escape(n) for n in MONTHS), key=len, reverse=True))

_NUMERIC = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})")
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_DAY_MONTH = re.compile(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_NAMES})\.?,?\s+(\d{{4}})", re.I)
_MONTH_DAY = re.compile(rf"({MONTH_NAMES})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})", re.I)


def ascii_digits(text: str) -> str:
    """Every Unicode decimal digit (Devanagari, Gujarati, ...) as its ASCII digit."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)


def _date(y: str, m: str | int, d: str) -> dt.date | None:
    try:
        return dt.date(int(y), int(m), int(d))
    except ValueError:
        return None


def parse_date(text: str) -> dt.date | None:
    """The date the whole of ``text`` spells, or None. Never guesses a partial date."""
    t = ascii_digits(text.strip())
    if m := _ISO.fullmatch(t):
        return _date(m[1], m[2], m[3])
    if m := _NUMERIC.fullmatch(t):
        return _date(m[3], m[2], m[1])
    if m := _DAY_MONTH.fullmatch(t):
        return _date(m[3], MONTHS[m[2].lower()], m[1])
    if m := _MONTH_DAY.fullmatch(t):
        return _date(m[3], MONTHS[m[1].lower()], m[2])
    return None


_AMOUNT = re.compile(r"\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?")


def parse_number(text: str) -> Decimal | None:
    """A plain or grouped number (1,234.50 or Indian 1,00,000), or None.
    Grouping must be well-formed: the last group has 3 digits, earlier ones 2 or 3."""
    t = ascii_digits(text.strip())
    if not _AMOUNT.fullmatch(t):
        return None
    whole = t.split(".")[0]
    groups = whole.split(",")
    if len(groups) > 1 and (len(groups[-1]) != 3 or any(len(g) not in (2, 3) for g in groups[1:])):
        return None
    try:
        return Decimal(t.replace(",", ""))
    except InvalidOperation:  # pragma: no cover - the regex admits only valid numbers
        return None
