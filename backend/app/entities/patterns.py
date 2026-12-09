"""Deterministic entity extractors (SPEC FR-ENT-1, FR-ENT-2; M4-PLAN §5.1).

``find_entities(text)`` scans one block's ``normalized_text`` and returns non-overlapping
hits with spans into that text. Every regex has bounded repetition and no nested
quantifiers, so a scan stays linear in the block length (SECURITY T22).

``checksum_valid`` says only that a number is well-formed. It never means the number was
issued to anyone or is authentic.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.entities.checksums import gstin_valid, verhoeff_valid
from app.entities.values import MONTH_NAMES, ascii_digits, parse_date, parse_number

EXTRACTOR_VERSION = "saarthi-ent/1"
SENSITIVE = frozenset({"aadhaar_like", "pan", "phone"})
TYPES = (
    "gstin",
    "ifsc",
    "pan",
    "aadhaar_like",
    "email",
    "url",
    "phone",
    "money",
    "date",
    "document_number",
    "organisation",
)
_PRIORITY = {t: i for i, t in enumerate(TYPES)}


@dataclass(frozen=True)
class EntityHit:
    entity_type: str
    start: int
    end: int
    text: str
    normalized_value: str
    method: str
    checksum_valid: bool | None = None

    @property
    def sensitive(self) -> bool:
        return self.entity_type in SENSITIVE


def _nfc(pattern: str) -> str:
    return unicodedata.normalize("NFC", pattern)


_ID_L = r"(?<![A-Za-z0-9])"
_ID_R = r"(?![A-Za-z0-9])"
_GSTIN = re.compile(rf"{_ID_L}[0-9]{{2}}[A-Z]{{5}}[0-9]{{4}}[A-Z][1-9A-Z]Z[0-9A-Z]{_ID_R}")
_IFSC = re.compile(rf"{_ID_L}[A-Z]{{4}}0[A-Z0-9]{{6}}{_ID_R}")
_PAN = re.compile(rf"{_ID_L}[A-Z]{{3}}[ABCFGHJLPT][A-Z][0-9]{{4}}[A-Z]{_ID_R}")
_AADHAAR = re.compile(r"(?<![\w+])[2-9][0-9]{3}([ -]?)[0-9]{4}\1[0-9]{4}(?![\w])")
_EMAIL = re.compile(
    r"(?<![\w.+%-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}"
    r"(?:\.[A-Za-z0-9-]{1,63}){0,8}\.[A-Za-z]{2,24}(?![\w-])"
)
_URL = re.compile(r"(?<![\w])https?://[^\s<>\"'()\[\]{}]{1,2048}")
_PHONE = re.compile(
    r"(?<![\w+])(?:"
    r"(?:(?:\+|00)91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}"  # Indian mobile
    r"|0\d{2,4}[ -]\d{6,8}"  # Indian landline with STD code
    r"|\+(?!91)\d{1,3}[ -]?\d{1,4}(?:[ -]?\d{2,4}){2,4}"  # international
    r")(?![\w])"
)
_DATE = re.compile(
    _nfc(
        r"(?<![\w/-])(?<!\d\.)(?:\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}|\d{4}-\d{1,2}-\d{1,2}"
        rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{MONTH_NAMES})\.?,?\s+\d{{4}}"
        rf"|(?:{MONTH_NAMES})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})(?![\w/-])(?!\.\d)"
    ),
    re.I,
)
_SCALE = {"lakh": 100_000, "lakhs": 100_000, "crore": 10_000_000, "crores": 10_000_000}
_SCALE.update({_nfc("लाख"): 100_000, _nfc("करोड़"): 10_000_000})
_SCALE.update({_nfc("લાખ"): 100_000, _nfc("કરોડ"): 10_000_000})
_SCALES = "|".join(sorted(map(re.escape, _SCALE), key=len, reverse=True))
_NUM = r"\d[\d,]{0,30}(?:\.\d{1,4})?"
_MONEY_PREFIX = re.compile(
    _nfc(rf"(₹|Rs\.?|INR|US\$|USD|\$)\s?({_NUM})(?:\s?({_SCALES}))?(?![\w])"), re.I
)
_MONEY_SUFFIX = re.compile(
    _nfc(rf"(?<![\w.,])({_NUM})\s?(?:/-\s?)?(INR|USD|rupees|रुपये|रुपए|રૂપિયા)(?![\w])"), re.I
)
_DOC_LABEL = _nfc(
    r"(?:(?:invoice|bill|ref(?:erence)?|order|po|receipt|document|doc|challan|letter)\.?\s*"
    r"(?:no\.?|number|#)|बीजक संख्या|चालान संख्या|पत्रांक|संदर्भ संख्या"
    r"|બિલ નંબર|ઇન્વોઇસ નંબર|સંદર્ભ નંબર)"
)
_DOC_NUMBER = re.compile(
    rf"(?<![\w]){_DOC_LABEL}\s*[:.\-\u2013]?\s*([A-Za-z0-9][A-Za-z0-9/\-]{{1,39}})(?![\w/-])", re.I
)
_ORG = re.compile(
    _nfc(
        r"(?<![\w])((?:[A-Z][\w&.'-]{0,40}\s+){1,6}"
        r"(?:Pvt\.?\s+Ltd\.?|Private\s+Limited|Limited|Ltd\.?|LLP|Inc\.?)"
        r"|(?:[\u0900-\u0963\u0970-\u097F]{1,40}\s+){1,6}(?:प्राइवेट\s+)?लिमिटेड"
        r"|(?:[\u0A80-\u0AE5\u0AF0-\u0AFF]{1,40}\s+){1,6}(?:પ્રાઇવેટ\s+)?લિમિટેડ)"
        r"(?![\w])"
    )
)


def _hit(kind: str, m: re.Match[str], value: str, group: int = 0, **kw: bool | None) -> EntityHit:
    method = "heuristic" if kind == "organisation" else "regex"
    if kind == "document_number":
        method = "label"
    return EntityHit(kind, m.start(group), m.end(group), m[group], value, method, **kw)


def _money(amount: str, currency: str, scale: str | None) -> str | None:
    number = parse_number(amount)
    if number is None:
        return None
    if scale:
        number *= _SCALE[scale.lower()]
    code = "USD" if "$" in currency or currency.upper() == "USD" else "INR"
    return f"{code} {number:f}"


def _phone(text: str) -> str | None:
    digits = ascii_digits(text)
    plus = digits.startswith("+")
    digits = re.sub(r"\D", "", digits)
    if plus:
        return f"+{digits}" if 8 <= len(digits) <= 15 else None
    if digits.startswith("0091"):
        digits = digits[4:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return f"+91{digits}"
    return digits if 10 <= len(digits) <= 12 else None  # landline: kept as dialled


def _candidates(text: str) -> list[EntityHit]:
    hits: list[EntityHit] = []
    for m in _GSTIN.finditer(text):
        hits.append(_hit("gstin", m, m[0], checksum_valid=gstin_valid(m[0])))
    hits += [_hit("ifsc", m, m[0]) for m in _IFSC.finditer(text)]
    hits += [_hit("pan", m, m[0]) for m in _PAN.finditer(text)]
    for m in _AADHAAR.finditer(text):
        digits = re.sub(r"\D", "", m[0])
        hits.append(_hit("aadhaar_like", m, digits, checksum_valid=verhoeff_valid(digits)))
    hits += [_hit("email", m, m[0].lower()) for m in _EMAIL.finditer(text)]
    for m in _URL.finditer(text):
        url = m[0].rstrip(".,;:!?")
        hits.append(EntityHit("url", m.start(), m.start() + len(url), url, url, "regex"))
    for m in _PHONE.finditer(text):
        if (value := _phone(m[0])) is not None:
            hits.append(_hit("phone", m, value))
    for m in _DATE.finditer(text):
        if (day := parse_date(m[0])) is not None:
            hits.append(_hit("date", m, day.isoformat()))
    for m in _MONEY_PREFIX.finditer(text):
        if (value := _money(m[2], m[1], m[3])) is not None:
            hits.append(_hit("money", m, value))
    for m in _MONEY_SUFFIX.finditer(text):
        if (value := _money(m[1], m[2], None)) is not None:
            hits.append(_hit("money", m, value))
    for m in _DOC_NUMBER.finditer(text):
        if any(c.isdigit() for c in m[1]):
            hits.append(_hit("document_number", m, m[1].upper(), group=1))
    for m in _ORG.finditer(text):
        hits.append(_hit("organisation", m, " ".join(m[0].split())))
    return hits


def find_entities(text: str) -> list[EntityHit]:
    """Non-overlapping hits in text order. Longer matches win; ties go by type priority."""
    chosen: list[EntityHit] = []
    taken: list[tuple[int, int]] = []
    ordered = sorted(
        _candidates(text), key=lambda h: (-(h.end - h.start), _PRIORITY[h.entity_type], h.start)
    )
    for h in ordered:
        if all(h.end <= s or h.start >= e for s, e in taken):
            chosen.append(h)
            taken.append((h.start, h.end))
    return sorted(chosen, key=lambda h: h.start)


def mask(entity_type: str, value: str) -> str:
    """Masked display form (FR-ENT-3): every letter or digit except the last 4 becomes X;
    separators are kept, so ``2345 6789 0123`` becomes ``XXXX XXXX 0123``."""
    return mask_text(value) if entity_type in SENSITIVE else value


def mask_text(value: str) -> str:
    """``mask`` for any sensitive text. Under 8 letters and digits nothing is kept, so a
    short value is never mostly revealed by its last 4."""
    keep = 4 if sum(ch.isalnum() for ch in value) >= 8 else 0
    out = []
    for ch in reversed(value):
        if ch.isalnum() and keep:
            out.append(ch)
            keep -= 1
        else:
            out.append("X" if ch.isalnum() else ch)
    return "".join(reversed(out))
