"""Normaliser (SPEC FR-NORM-1..5, M3-PLAN §4 and PR 3.1 acceptance)."""

from __future__ import annotations

import time
import unicodedata
from collections import Counter
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain import ParsedBlock, ParsedPage
from app.enums import BlockSource, BlockType, TextSource
from app.normalization.layout import find_headers_footers
from app.normalization.text import compare_form, normalize, removal_class

N = lambda s: normalize(s).text  # noqa: E731

# Characters the rules treat specially, mixed with arbitrary text.
SPECIAL = list(
    "aZé-.,\n\r\t \u00a0\u202f\u2000\u2001\u205f\u3000"
    "\u200b\u200c\u200d\u00ad\ufeff\u200e\u202e\u2066\u061c"
    "\x00\x01\x0c\x7f\x85\x9f\ufffd\ue000"
    "कखग़ज़क़य़़्िं।॥०९"
    "કખ઼્િ૦૯"
    "অত়த்̧́"
)
TEXT = st.text(alphabet=st.sampled_from(SPECIAL) | st.characters(), max_size=80)
PROPS = settings(derandomize=True, max_examples=400, deadline=None)


def _kept_classes(s: str) -> Counter[str]:
    """Letters, marks, digits and punctuation (minus '-', which de-hyphenation may drop)."""
    return Counter(c for c in s if unicodedata.category(c)[0] in "LMNP" and c != "-")


@PROPS
@given(TEXT)
def test_idempotent(s: str) -> None:
    assert N(N(s)) == N(s)


@PROPS
@given(TEXT)
def test_output_is_nfc_and_input_unchanged(s: str) -> None:
    before = str(s)
    out = N(s)
    assert unicodedata.is_normalized("NFC", out)
    assert s == before


@PROPS
@given(TEXT)
def test_no_letter_mark_digit_or_punctuation_removed(s: str) -> None:
    # Reference: the input with the FR-NORM-1 removals applied, then NFC (canonical forms only).
    flat = s.replace("\r\n", "\n").replace("\r", "\n")
    ref = unicodedata.normalize("NFC", "".join(c for c in flat if removal_class(c) is None))
    assert _kept_classes(N(s)) == _kept_classes(ref)
    for ch in "\u200b\u200c\u200d\ufffd\ue000":
        assert N(s).count(ch) == ref.count(ch)


@PROPS
@given(TEXT)
def test_removal_counts_match_removed_characters(s: str) -> None:
    flat = s.replace("\r\n", "\n").replace("\r", "\n")
    expected = Counter(c for c in (removal_class(ch) for ch in flat) if c)
    assert normalize(s).removed == dict(expected)


@pytest.mark.parametrize("cp", range(0x0958, 0x0960))
def test_nukta_letters_canonically_equivalent(cp: int) -> None:
    src = f"क {chr(cp)}ा"
    out = N(src)
    assert out == unicodedata.normalize("NFC", src)
    assert chr(cp) not in out  # composition exclusion: stored decomposed
    assert unicodedata.decomposition(chr(cp)).split() == [f"{ord(c):04X}" for c in out[2:4]]
    assert out[3] == "़"
    assert unicodedata.normalize("NFD", out) == unicodedata.normalize("NFD", src)


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        ("a\tb", "a\tb"),  # single tab kept
        ("a \t  b", "a\tb"),  # run containing a tab -> one tab
        ("a    b", "a b"),
        ("a\u00a0b", "a\u00a0b"),  # single NBSP kept
        ("a\u202fb", "a\u202fb"),  # single narrow NBSP kept
        ("a\u00a0 b", "a b"),
        ("a\u2000\u3000b", "a b"),
        ("a\u200bb", "a\u200bb"),  # ZWSP kept
        ("  क ख  \n  ग  ", "क ख\nग"),  # trimmed per line (non-Latin: no reflow)
        ("a\n\n\nb", "a\n\n\nb"),  # blank lines kept
        ("a\r\nb\rc", "a b c"),  # line endings unified, then Latin reflow
        ("x\x00y\x1fz\x7f\x85\x9f", "xyz"),  # C0, DEL, C1 removed
        ("soft\u00adhyphen", "softhyphen"),
        ("\ufeffbom\ufeffin", "bomin"),
        ("\u200eLTR\u200f \u202aemb\u202c \u2066iso\u2069 \u061c", "LTR emb iso"),
        ("क्\u200dष क्\u200cष", "क्\u200dष क्\u200cष"),  # ZWJ, ZWNJ kept
        ("किं । ॥ ०१२ ૦૧૨ 123", "किं । ॥ ०१२ ૦૧૨ 123"),  # marks, dandas, digits
        ("¿Qué? «x» — “y”!", "¿Qué? «x» — “y”!"),  # punctuation
        ("é", "é"),  # NFC composition
        ("a\ufffdb\ue000c", "a\ufffdb\ue000c"),  # corruption markers kept
        ("আমার নাম ়", "আমার নাম ়"),  # Bengali unchanged apart from NFC
        ("தமிழ் உரை", "தமிழ் உரை"),  # Tamil unchanged
        ("", ""),
    ],
)
def test_character_table(src: str, expected: str) -> None:
    assert N(src) == expected


def test_removal_classes_are_counted() -> None:
    r = normalize("a\x00\x00\u00ad\ufeff\u200eb")
    assert r.removed == {"bidi_control": 1, "bom": 1, "control": 2, "soft_hyphen": 1}
    assert normalize("plain").removed == {}


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        ("exam-\nple text", "example text"),  # de-hyphenation between Latin letters
        ("one line\nnext line", "one line next line"),  # reflow
        ("end.\nNext", "end. Next"),
        ("para\n\nnext", "para\n\nnext"),  # paragraph break kept
        ("हिंदी-\nपाठ", "हिंदी-\nपाठ"),  # Indic line ending in '-' untouched
        ("ગુજરાતી-\nલખાણ", "ગુજરાતી-\nલખાણ"),
        ("word-\nहिंदी", "word-\nहिंदी"),  # mixed: one side non-Latin
        ("हिंदी\nword", "हिंदी\nword"),
        ("Total 500\nnext", "Total 500\nnext"),  # digit is not a Latin letter
    ],
)
def test_latin_only_rules(src: str, expected: str) -> None:
    assert N(src) == expected


def test_compare_form() -> None:
    # NFKC (fullwidth), casefold, ZWSP removed, whitespace folded
    assert compare_form("  \uff21\uff22\uff23\u200b  def\n\tGHI ") == "abc def ghi"
    assert compare_form("Straße") == compare_form("STRASSE")
    assert compare_form("\u0958") == compare_form("\u0915\u093c")


def test_compare_form_not_reachable_from_persistence_code() -> None:
    app = Path(__file__).resolve().parents[1] / "app"
    users = [
        p.relative_to(app).as_posix()
        for p in app.rglob("*.py")
        if "compare_form" in p.read_text(encoding="utf-8")
    ]
    # M4 extraction matches labels and quotes in comparison form (M4-PLAN §5.3) but stores
    # only real spans of normalized_text; tests/test_extraction.py asserts that.
    # M5 folds only the search *query* (retrieval/query.py); chunk text is stored as real
    # block slices (tests/test_retrieval.py asserts that).
    # M6 measures a citation quote's length in comparison form (services/qa.py); the stored
    # citation is a real block span (tests/test_qa.py asserts that).
    assert sorted(users) == [
        "extraction/engine.py",
        "extraction/ground.py",
        "normalization/layout.py",
        "normalization/text.py",
        "retrieval/query.py",
        "services/qa.py",
    ]


@pytest.mark.parametrize(
    "src",
    [
        "a" * (1024 * 1024),  # 1 MiB single line
        "a " * (512 * 1024),
        "a" + " " * (1024 * 1024) + "b",  # one 1 MiB whitespace run
        "a" + "\u00a0 " * (256 * 1024) + "\t b",
        "ab\n" * (350 * 1024),  # 1 MiB of Latin lines: reflow on every line
        "ab-\ncd " * (128 * 1024),  # de-hyphenation everywhere
        "a" + "̧́" * 5000,  # 10,000 combining marks, mixed classes
        "\u202e" * 100_000 + "x",  # bidi flood
    ],
)
def test_pathological_input_is_fast(src: str) -> None:
    t0 = time.perf_counter()
    N(src)
    assert time.perf_counter() - t0 < 1.0


# --- FR-NORM-4: headers and footers --------------------------------------------------------


def _page(n: int, lines: list[tuple[str, float]], height: float = 800.0) -> ParsedPage:
    return ParsedPage(
        page_number=n,
        height=height,
        text_source=TextSource.NATIVE,
        blocks=[
            ParsedBlock(
                block_type=BlockType.PARAGRAPH,
                original_text=t,
                bbox=[50, top, 500, top + 12],
                extraction_method=BlockSource.NATIVE_PDF,
            )
            for t, top in lines
        ],
    )


def _doc(n_pages: int, repeat_on: int) -> list[ParsedPage]:
    return [
        _page(
            i + 1,
            ([("ACME Ltd — Annual Report", 20.0)] if i < repeat_on else [])
            + [(f"Body text {i}", 400.0)]
            + ([(f"Page {i + 1} of {n_pages} / पृष्ठ {i + 1}", 770.0)] if i < repeat_on else []),
        )
        for i in range(n_pages)
    ]


def test_headers_and_footers_tagged_at_60_percent() -> None:
    pages = _doc(5, repeat_on=3)  # 3/5 = 60%
    tags = find_headers_footers(pages)
    assert tags == {
        **{(p, 0): BlockType.HEADER for p in range(3)},
        **{(p, 2): BlockType.FOOTER for p in range(3)},
    }
    assert all(len(p.blocks) in (1, 3) for p in pages)  # nothing deleted or changed
    assert all(b.block_type is BlockType.PARAGRAPH for p in pages for b in p.blocks)


def test_below_60_percent_not_tagged() -> None:
    assert find_headers_footers(_doc(5, repeat_on=2)) == {}


@pytest.mark.parametrize("n", [1, 2])
def test_short_documents_never_tagged(n: int) -> None:
    assert find_headers_footers(_doc(n, repeat_on=n)) == {}


def test_same_text_at_different_positions_not_tagged() -> None:
    # The line drifts down the top band from page to page.
    pages = [_page(i + 1, [("Repeated line", 20.0 + i * 40)]) for i in range(4)]
    assert find_headers_footers(pages) == {}


def test_repeated_mid_page_line_not_tagged() -> None:
    pages = [_page(i + 1, [("Total amount", 400.0)]) for i in range(4)]
    assert find_headers_footers(pages) == {}


def test_blocks_without_geometry_or_text_ignored() -> None:
    pages = [_page(i + 1, [("123", 20.0), ("   ", 30.0)]) for i in range(4)]
    pages.append(ParsedPage(page_number=5, height=None, text_source=TextSource.NATIVE))
    assert find_headers_footers(pages) == {}
