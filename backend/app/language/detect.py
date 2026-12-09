"""Per-block language detection (SPEC FR-LANG-1..7, M3-PLAN §5.2-5.7).

Runs in the job child (E2). The py3langid model is loaded lazily on first use, so importing
this module (for ``is_mixed`` or ``distribution``) never loads numpy or the model.

``language_confidence`` is py3langid's uncalibrated softmax score among the recorded
candidate set: a detector score, not a probability. 0.5 does not mean 50% certainty.
"""

from __future__ import annotations

import functools
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal
from importlib.metadata import version
from typing import Any

from app.language.script import SCRIPT_TABLE_VERSION, dominant, runs
from app.parsers.quality import is_control

MIN_LETTERS = 20
MIN_CONFIDENCE = 0.5
MIXED_MIN_SHARE = 0.2
MIN_COVERAGE = 0.5
SUPPORTED = ("en", "hi", "gu", "mr", "ne")
DEVANAGARI = ("hi", "mr", "ne")
UND = "und"
_Q = Decimal("0.0001")

Languages = tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class BlockLanguage:
    language: str
    confidence: float | None
    languages: Languages
    script: str
    skipped: bool = False  # E5: contains a control character
    letters: int = 0
    assigned: dict[str, int] = field(default_factory=dict)

    @property
    def uncertain(self) -> bool:
        return self.language == UND

    @property
    def is_mixed(self) -> bool:
        return bool(is_mixed(self.languages))


@functools.cache
def _model() -> Any:
    from py3langid.langid import MODEL_FILE, LanguageIdentifier  # lazy: child only

    return LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)


def load() -> None:
    """Load the model now, so its load time is measured on its own (stage_timings_ms)."""
    _model()


def ranked(text: str) -> list[tuple[str, float]]:
    """Unrestricted model scores, best first. Tests replace this to probe thresholds."""
    return [(k, float(v)) for k, v in _model().rank(text)]


def _devanagari(text: str) -> tuple[str, str | None, float]:
    """(unrestricted top label, best of hi/mr/ne, its score renormalised over hi/mr/ne)."""
    scores = ranked(text)
    sub = {k: v for k, v in scores if k in DEVANAGARI}
    total = sum(sub.values())
    if total <= 0:
        return scores[0][0], None, 0.0
    best = max(sorted(sub), key=lambda k: sub[k])
    return scores[0][0], best, sub[best] / total


def shares(assigned: dict[str, int], letters: int) -> Languages:
    """Shares over all letters, 4 dp half-even; the largest absorbs rounding so the sum is <= 1,
    and exactly 1 when every letter is assigned. Sorted by share descending, then code."""
    if not assigned or letters <= 0:
        return ()
    q = {
        k: (Decimal(v) / Decimal(letters)).quantize(_Q, ROUND_HALF_EVEN)
        for k, v in assigned.items()
    }
    top = min(q, key=lambda k: (-q[k], k))
    total = sum(q.values())
    if sum(assigned.values()) == letters or total > 1:
        q[top] += Decimal(1) - total  # all assigned: sum exactly 1; otherwise never above 1
    return tuple(sorted(((k, float(v)) for k, v in q.items()), key=lambda x: (-x[1], x[0])))


def is_mixed(languages: Sequence[tuple[str, float]] | None) -> bool | None:
    if languages is None:
        return None
    return sum(1 for _, s in languages if s >= MIXED_MIN_SHARE) >= 2


def label(languages: Sequence[tuple[str, float]]) -> str:
    """The block or page label: the top entry when stored shares cover >= MIN_COVERAGE."""
    covered = sum(Decimal(str(s)) for _, s in languages)
    return languages[0][0] if languages and covered >= Decimal(str(MIN_COVERAGE)) else UND


def check_languages(language: str | None, languages: Sequence[tuple[str, float]]) -> None:
    """Parent-side re-check of data that crossed the process boundary (M3-PLAN §5.8).
    Raises ValueError; never trusts the child's label, order or rounding."""
    codes = [c for c, _ in languages]
    if len(codes) > len(SUPPORTED) or len(set(codes)) != len(codes):
        raise ValueError("languages: duplicate or too many codes")
    if any(c not in SUPPORTED for c in codes):
        raise ValueError("languages: unsupported code")
    if list(languages) != sorted(languages, key=lambda x: (-x[1], x[0])):
        raise ValueError("languages: not sorted")
    exact = [Decimal(str(s)) for _, s in languages]
    if any(d != d.quantize(_Q) or not 0 <= d <= 1 for d in exact) or sum(exact) > 1:
        raise ValueError("languages: share rounding or range")
    if language != label(languages):
        raise ValueError("language: does not match its shares")


def detect_block(normalized: str, original: str | None = None) -> BlockLanguage:
    src = normalized if original is None else original
    rs = runs(normalized)
    per_script: Counter[str] = Counter()
    for r in rs:
        per_script[r.script] += r.letters
    letters = sum(per_script.values())
    script = dominant(per_script)
    if any(is_control(c) for c in src):
        return BlockLanguage(UND, None, (), script, skipped=True, letters=letters)
    if letters < MIN_LETTERS:
        return BlockLanguage(UND, None, (), script, letters=letters)
    assigned: Counter[str] = Counter()
    conf: dict[str, float | None] = {}
    for r in rs:
        if r.script == "Gujr":
            assigned["gu"] += r.letters
            conf.setdefault("gu", None)
        elif r.script == "Latn":
            if r.letters >= MIN_LETTERS:
                top, score = ranked(r.text)[0]
                if top != "en":
                    continue  # out-of-set Latin (or mojibake): unassigned
                conf["en"] = max(conf.get("en") or 0.0, score)
            else:
                conf.setdefault("en", None)
            assigned["en"] += r.letters
    if per_script["Deva"] >= MIN_LETTERS:
        top, best, score = _devanagari("".join(r.text for r in rs if r.script == "Deva"))
        if top in DEVANAGARI and best is not None and score >= MIN_CONFIDENCE:
            assigned[best] += per_script["Deva"]
            conf[best] = score
    langs = shares(dict(assigned), letters)
    lang = label(langs)
    c = conf.get(lang) if lang != UND else None
    return BlockLanguage(
        lang,
        None if c is None else round(c, 6),
        langs,
        script,
        letters=letters,
        assigned=dict(assigned),
    )


def distribution(blocks: Iterable[BlockLanguage]) -> tuple[str, Languages]:
    """FR-LANG-5: letter-weighted over evaluated, non-skipped blocks -> (primary, languages)."""
    assigned: Counter[str] = Counter()
    letters = 0
    for b in blocks:
        if b.skipped:
            continue
        letters += b.letters
        assigned.update(b.assigned)
    langs = shares(dict(assigned), letters)
    return label(langs), langs


def components() -> dict[str, Any]:
    """Provenance for processing_runs.components (E6)."""
    return {
        "script_profiler": SCRIPT_TABLE_VERSION,
        "language_detector": {
            "name": "py3langid",
            "version": version("py3langid"),
            "numpy": version("numpy"),
            "mode": "norm_probs",
            "score": "uncalibrated softmax among the candidate set; not a probability",
            "supported": list(SUPPORTED),
            "latin_gate": "en",
            "devanagari_gate": list(DEVANAGARI),
            "devanagari_score": "renormalised over gate",
            "gujarati": "by_script",
            "min_letters": MIN_LETTERS,
            "min_confidence": MIN_CONFIDENCE,
            "mixed_min_share": MIXED_MIN_SHARE,
            "min_coverage": MIN_COVERAGE,
        },
    }
