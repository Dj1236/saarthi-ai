"""Chunking of persisted blocks for retrieval (docs/SECOND_HALF_PLAN.md M5, AC-5.1).

Pure functions: no DB, no I/O. A chunk is a run of consecutive blocks of ONE page, joined
with ``\\n``. ``spans`` records, for every piece, the block it came from, the slice of that
block's ``normalized_text`` and where the slice sits in the chunk, so every chunk character
maps back to real block text. Nothing is rewritten: the chunk is only slices and newlines.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

CHUNKER_VERSION = "saarthi-chunk/1"
MAX_CHARS = 800
_SKIP_TYPES = frozenset({"header", "footer"})
_OCR = "ocr_tesseract"
# Sentence ends used by M3 (ARCHITECTURE §6): Latin, danda and double danda.
_SENTENCE_END = re.compile(r"[.?!।॥]\s+")
_JOINERS = frozenset({"\u200c", "\u200d"})
_VIRAMA_CLASS = 9  # Unicode canonical combining class of every Indic virama


@dataclass(frozen=True)
class BlockIn:
    id: str
    sequence: int
    block_type: str
    extraction_method: str
    text: str  # normalized_text
    language: str | None = None


@dataclass(frozen=True)
class Span:
    block_id: str
    block_start: int  # slice of the block's normalized_text
    block_end: int
    chunk_start: int  # where that slice sits in the chunk text


@dataclass
class ChunkOut:
    text: str
    spans: list[Span] = field(default_factory=list)
    language: str | None = None


def select_blocks(text_source: str, blocks: list[BlockIn]) -> list[BlockIn]:
    """One text source per page, so a passage is never indexed twice. A ``mixed`` page was
    OCR'd because its native text was missing or garbled (ARCHITECTURE §4b), so its OCR
    blocks are used, unless OCR produced none. Headers and footers are left out."""
    kept = [b for b in blocks if b.block_type not in _SKIP_TYPES and b.text.strip()]
    if text_source == "mixed":
        ocr = [b for b in kept if b.extraction_method == _OCR]
        kept = ocr or kept
    return sorted(kept, key=lambda b: b.sequence)


def _safe_cut(text: str, cut: int) -> int:
    """Move a hard cut left so it never separates a base letter from its combining marks
    (matras, nukta, virama), a ZWJ/ZWNJ, or a consonant from the virama before it (a
    conjunct such as क्ष). If the window has no safe place, the original cut is kept."""
    i = cut
    while 0 < i < len(text) and (
        unicodedata.category(text[i]).startswith("M")
        or text[i] in _JOINERS
        or text[i - 1] in _JOINERS
        or unicodedata.combining(text[i - 1]) == _VIRAMA_CLASS
    ):
        i -= 1
    return i if i > 0 else cut


def _pieces(text: str, limit: int) -> list[tuple[int, int]]:
    """Split one long block into slices of at most ``limit`` characters: at sentence ends,
    else at whitespace, else at a cluster-safe hard cut."""
    out: list[tuple[int, int]] = []
    start = 0
    while len(text) - start > limit:
        window = text[start : start + limit]
        ends = [m.end() for m in _SENTENCE_END.finditer(window)]
        cut = ends[-1] if ends and ends[-1] > limit // 4 else 0
        if not cut:
            space = window.rfind(" ")
            cut = space + 1 if space > limit // 4 else _safe_cut(text, start + limit) - start
        out.append((start, start + cut))
        start += cut
    out.append((start, len(text)))
    return [(s, e) for s, e in out if text[s:e].strip()]


def _language(langs: Counter[str]) -> str | None:
    known = [(n, code) for code, n in langs.items() if code and code != "und"]
    return max(known)[1] if known else None


def chunk_page(blocks: list[BlockIn], limit: int = MAX_CHARS) -> list[ChunkOut]:
    """Pack consecutive block slices into chunks of at most ``limit`` characters."""
    chunks: list[ChunkOut] = []
    current = ChunkOut(text="")
    langs: Counter[str] = Counter()

    def flush() -> None:
        nonlocal current, langs
        if current.spans:
            current.language = _language(langs)
            chunks.append(current)
        current, langs = ChunkOut(text=""), Counter()

    for block in blocks:
        for s, e in _pieces(block.text, limit):
            piece = block.text[s:e]
            sep = "\n" if current.spans else ""
            if current.spans and len(current.text) + len(sep) + len(piece) > limit:
                flush()
                sep = ""
            current.spans.append(Span(block.id, s, e, len(current.text) + len(sep)))
            current.text += sep + piece
            langs[block.language or ""] += e - s
    flush()
    return chunks
