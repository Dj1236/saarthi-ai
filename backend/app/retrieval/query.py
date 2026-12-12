"""Query terms and a safe FTS5 MATCH expression (M5).

User text never reaches FTS5 syntax: it is split into terms (runs of letters, combining
marks and digits, so matras, nukta, virama and ZWJ/ZWNJ stay inside their word) and each
term becomes a double-quoted FTS5 string. Operators such as ``NEAR``, ``*`` or ``:`` in
the query are therefore plain text.
"""

from __future__ import annotations

import unicodedata

from app.normalization.text import compare_form

MAX_TERMS = 32
_JOINERS = frozenset({"\u200c", "\u200d"})


def _word_char(ch: str) -> bool:
    return ch in _JOINERS or unicodedata.category(ch)[0] in "LMN"


def terms(query: str) -> list[str]:
    """Distinct terms in comparison form, in query order, at most ``MAX_TERMS``."""
    out: list[str] = []
    word: list[str] = []
    for ch in compare_form(query) + " ":
        if _word_char(ch):
            word.append(ch)
            continue
        if word:
            term = "".join(word).strip("\u200c\u200d")
            if term and term not in out:
                out.append(term)
            word = []
    return out[:MAX_TERMS]


def match_expression(query_terms: list[str]) -> str | None:
    """OR of quoted terms (BM25 then ranks chunks with more and rarer terms first)."""
    if not query_terms:
        return None
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in query_terms)
