"""Inferred page and document language, rule ``saarthi-lang-agg/1`` (docs/M4-PLAN.md §8).

A separate inference over M3 block results: block labels, M3 page and document fields
and every M3 threshold stay as they are. It differs from ``detect.distribution`` in one
way only: letters of *short* blocks (under ``MIN_LETTERS``) in a supported script are
neutral, so form-like pages made of many short lines are judged on their decided text.

Rules, in order (every number is an existing M3 constant):
1. Long, non-skipped blocks give the evidence: their assigned letters. All their letters
   count in the denominator, including blocks that came out ``und``.
2. Short blocks add their letters in unsupported scripts to the denominator; their
   letters in Latn, Deva and Gujr are neutral but counted per script.
3. Fewer than ``MIN_LETTERS`` assigned letters: ``und`` (insufficient_evidence).
4. Assigned shares covering less than ``MIN_COVERAGE``: ``und`` (low_coverage).
5. Short supported-script letters outnumber the assigned letters and less than
   ``MIN_COVERAGE`` of them are in the top language's script: ``und`` (script_conflict).
6. Otherwise the top language.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from app.language.detect import MIN_COVERAGE, MIN_LETTERS, UND, BlockLanguage, Languages
from app.language.detect import label as coverage_label
from app.language.detect import shares as share_of
from app.language.script import runs

RULE = "saarthi-lang-agg/1"
SUPPORTED_SCRIPTS = ("Latn", "Deva", "Gujr")
SCRIPT_OF = {"en": "Latn", "hi": "Deva", "mr": "Deva", "ne": "Deva", "gu": "Gujr"}


@dataclass(frozen=True)
class Inference:
    language: str
    languages: Languages
    assigned_letters: int
    denominator_letters: int
    short_supported_letters: int
    reason: str | None  # None when a language was inferred


def infer(blocks: Iterable[tuple[BlockLanguage, str]]) -> Inference:
    """``blocks`` pairs each M3 block result with the block's normalised text."""
    assigned: Counter[str] = Counter()
    denominator = 0
    short: Counter[str] = Counter()
    for result, text in blocks:
        if result.skipped:
            continue
        if result.letters >= MIN_LETTERS:
            denominator += result.letters
            assigned.update(result.assigned)
            continue
        for r in runs(text):
            if r.script in SUPPORTED_SCRIPTS:
                short[r.script] += r.letters
            else:
                denominator += r.letters
    total = sum(assigned.values())
    short_total = sum(short.values())
    langs = share_of(dict(assigned), denominator)

    def verdict(language: str, reason: str | None) -> Inference:
        return Inference(language, langs, total, denominator, short_total, reason)

    if total < MIN_LETTERS:
        return verdict(UND, "insufficient_evidence")
    top = coverage_label(langs)
    if top == UND:
        return verdict(UND, "low_coverage")
    in_script = Decimal(short[SCRIPT_OF[top]])
    if short_total > total and in_script < Decimal(str(MIN_COVERAGE)) * short_total:
        return verdict(UND, "script_conflict")
    return verdict(top, None)
