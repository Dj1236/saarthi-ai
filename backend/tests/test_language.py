"""Script profiler and detector (SPEC FR-LANG-1..7, M3-PLAN §5, PR 3.2 acceptance).

Fixtures are SYNTHETIC sentences from docs/evaluation/m3-detector-benchmark (NOT REVIEWED).
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from app.language import detect
from app.language.detect import (
    MIN_CONFIDENCE,
    UND,
    components,
    detect_block,
    distribution,
    is_mixed,
    label,
    shares,
)
from app.language.script import dominant, runs

EN = "The invoice must be paid within thirty days of the delivery date."
HI = "इस महीने की बिजली का बिल अगले सप्ताह तक भरना होगा।"
MR = "या महिन्याचे वीज बिल पुढच्या आठवड्यापर्यंत भरावे लागेल."
NE = "यो महिनाको बिजुलीको बिल अर्को हप्तासम्म तिर्नुपर्नेछ।"
GU = "આ મહિનાનું વીજળી બિલ આવતા અઠવાડિયા સુધીમાં ભરવાનું રહેશે."


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Detection must be offline: any socket use fails the test."""

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("network access during language detection")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        (EN, "en"),
        (HI, "hi"),
        (MR, "mr"),
        (NE, "ne"),
        (GU, "gu"),
        ("बच्चों को परीक्षा भवन में मोबाइल फोन ले जाने की अनुमति नहीं है।", "hi"),
        ("विद्यार्थ्यांना परीक्षा केंद्रात मोबाईल फोन नेण्याची परवानगी नाही.", "mr"),
        ("विद्यार्थीहरूलाई परीक्षा भवनमा मोबाइल फोन लैजान अनुमति छैन।", "ne"),
    ],
)
def test_supported_languages(text: str, lang: str) -> None:
    r = detect_block(text)
    assert (r.language, r.uncertain, r.languages) == (lang, False, ((lang, 1.0),))
    if lang == "gu":
        assert r.confidence is None  # by script: no model decided
    else:
        assert r.confidence is not None
        assert MIN_CONFIDENCE <= r.confidence <= 1


@pytest.mark.parametrize(
    ("text", "script"),
    [
        ("অনুগ্রহ করে আবেদনপত্রের সাথে পরিচয়পত্র জমা দিন।", "Beng"),
        ("தயவுசெய்து விண்ணப்பத்துடன் உங்கள் அடையாள அட்டையை சமர்ப்பிக்கவும்.", "Taml"),
        ("ਕਿਰਪਾ ਕਰਕੇ ਅਰਜ਼ੀ ਦੇ ਨਾਲ ਆਪਣਾ ਪਛਾਣ ਪੱਤਰ ਜਮ੍ਹਾਂ ਕਰੋ।", "Guru"),
        ("براہ کرم درخواست کے ساتھ اپنا شناختی کارڈ جمع کرائیں۔", "Arab"),  # noqa: RUF001
        ("Пожалуйста, приложите к заявлению удостоверение личности.", "Cyrl"),
        (
            "请在申请表中附上您的身份证件\uff0c并在截止日期前提交。请在申请表中附上您的身份证件。",
            "Hani",
        ),
        ("Veuillez joindre votre pièce d'identité à la demande avant vendredi.", "Latn"),
        ("Por favor adjunte su documento de identidad a la solicitud antes del viernes.", "Latn"),
        ("सर्वे भवन्तु सुखिनः सर्वे सन्तु निरामयाः सर्वे भद्राणि पश्यन्तु।", "Deva"),  # Sanskrit
        ("हांव गोंयांत रावता आनी म्हाका कोंकणी भास उलोवंक आवडटा.", "Deva"),  # Konkani
        (HI.encode().decode("cp1252", errors="replace"), "Latn"),  # mojibake
    ],
)
def test_unsupported_languages_and_scripts_are_und(text: str, script: str) -> None:
    r = detect_block(text)
    assert (r.language, r.uncertain, r.confidence, r.languages, r.script) == (
        UND,
        True,
        None,
        (),
        script,
    )


def test_known_limit_bhojpuri_is_labelled_hindi() -> None:
    """P-6: a Devanagari language unknown to the model cannot be rejected. Asserted so that a
    change in this behaviour is noticed; documented in LIMITS.md."""
    assert detect_block("हम काल्ह बजार जाइब आ उहाँ से तरकारी कीन के ले आइब।").language == "hi"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "\u00a0\u200b",
        "12345",
        "०१२३४५",
        "₹ 1,25,000.00",
        "15/08/2024",
        "---- ****",
        "कुल राशि",
        "Thank you",
        "આભાર",
        "भारत सरकार",
        "प्रमाणपत्र",
    ],
)
def test_empty_digits_short_and_ambiguous_are_und(text: str) -> None:
    r = detect_block(text)
    assert (r.language, r.uncertain, r.languages, r.skipped) == (UND, True, (), False)


@pytest.mark.parametrize(
    "original",
    [
        HI[:20] + "\x00" + HI[20:],
        GU[:20] + "\x7f" + GU[20:],
        EN + "\x0c",
        HI[:20] + "\u0085" + HI[20:],
        EN.encode("utf-16-le").decode("latin-1"),
    ],
)
def test_control_characters_skip_detection(original: str) -> None:
    """E5: decided on original_text, even though the normaliser has removed the controls."""
    normalized = "".join(c for c in original if c not in "\x00\x7f\x0c\u0085")
    r = detect_block(normalized, original)
    assert (r.language, r.uncertain, r.skipped, r.languages) == (UND, True, True, ())
    assert distribution([r]) == (UND, ())  # excluded from distributions


def test_replacement_character_keeps_language() -> None:
    assert detect_block(HI.replace("ि", "\ufffd")).language == "hi"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Please submit the form आज संध्याकाळपर्यंत अर्ज जमा करा.", {"en", "mr"}),
        ("Please submit the form आज बेलुकासम्म निवेदन पेश गर्नुहोस्।", {"en", "ne"}),
        ("The meeting is scheduled for Monday. बैठक सोमवार को सुबह दस बजे होगी।", {"en", "hi"}),
        ("Total amount payable કુલ ચૂકવવાપાત્ર રકમ છે.", {"en", "gu"}),
    ],
)
def test_mixed_blocks(text: str, expected: set[str]) -> None:
    r = detect_block(text)
    assert {k for k, _ in r.languages} == expected
    assert r.is_mixed
    assert sum(s for _, s in r.languages) == pytest.approx(1.0)


def test_short_devanagari_fragment_stays_unassigned() -> None:
    r = detect_block("Please send the invoice कल तक ज़रूर भेज दीजिए।")
    assert r.language == "en"
    assert [k for k, _ in r.languages] == ["en"]
    assert sum(s for _, s in r.languages) < 1  # the Hindi letters are unassigned, not forced
    assert not r.is_mixed


def test_unsupported_majority_gives_und_but_keeps_shares() -> None:
    r = detect_block("Total amount payable is due. கட்டணத்தை அடுத்த வாரத்திற்குள் செலுத்த வேண்டும்.")
    assert (r.language, r.script) == (UND, "Taml")
    assert [k for k, _ in r.languages] == ["en"]
    assert r.languages[0][1] < 0.5
    r = detect_block(EN + " অনুগ্রহ করে জমা দিন।")
    assert r.language == "en"
    assert r.languages[0][1] < 1


# --- exact boundaries ----------------------------------------------------------------------


def test_letter_boundary_19_and_20() -> None:
    assert detect_block("ક" * 19).language == UND
    assert detect_block("ક" * 20).language == "gu"
    assert (
        detect_block("ક" * 19 + " 12345 !!").language == UND
    )  # digits and punctuation are not letters


def _fake(monkeypatch: pytest.MonkeyPatch, top: str, hi: float) -> None:
    rest = (1 - hi) / 2
    monkeypatch.setattr(
        detect, "ranked", lambda _t: [(top, 0.9), ("hi", hi), ("mr", rest), ("ne", rest)]
    )


@pytest.mark.parametrize(("score", "lang"), [(0.4999, UND), (0.5, "hi"), (0.5001, "hi")])
def test_confidence_threshold_boundary(
    monkeypatch: pytest.MonkeyPatch, score: float, lang: str
) -> None:
    _fake(monkeypatch, "hi", score)
    r = detect_block("क" * 25)
    assert r.language == lang
    assert r.confidence == (None if lang == UND else pytest.approx(score))


def test_devanagari_gate_rejects_unrestricted_label_outside_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake(monkeypatch, "sa", 0.99)
    assert detect_block("क" * 25).language == UND


def test_no_feature_input_scores_uniformly_and_abstains() -> None:
    _top, _best, score = detect._devanagari("")
    assert score == pytest.approx(1 / 3, abs=1e-6)
    assert score < MIN_CONFIDENCE
    assert sum(s for _, s in detect.ranked(HI)) == pytest.approx(1.0, abs=1e-5)


@pytest.mark.parametrize(
    ("languages", "mixed"),
    [
        ((("en", 0.8), ("hi", 0.2)), True),
        ((("en", 0.8001), ("hi", 0.1999)), False),
        ((("en", 1.0),), False),
        ((), False),
        (None, None),
    ],
)
def test_is_mixed_boundary(
    languages: tuple[tuple[str, float], ...] | None, mixed: bool | None
) -> None:
    assert is_mixed(languages) is mixed


@pytest.mark.parametrize(
    ("languages", "expected"),
    [
        ((("en", 0.5),), "en"),
        ((("en", 0.4999),), UND),
        ((("en", 0.3), ("hi", 0.2)), "en"),
        ((), UND),
    ],
)
def test_coverage_boundary(languages: tuple[tuple[str, float], ...], expected: str) -> None:
    assert label(languages) == expected


def test_share_arithmetic() -> None:
    assert shares({"en": 1, "hi": 1, "gu": 1}, 3) == (
        ("en", 0.3334),
        ("gu", 0.3333),
        ("hi", 0.3333),
    )
    assert shares({"en": 2, "hi": 1}, 7) == (
        ("en", 0.2857),
        ("hi", 0.1429),
    )  # sum < 1: rest unassigned
    assert shares({}, 10) == ()
    s = shares({"a": 1, "b": 1, "c": 1}, 3)
    assert sum(v for _, v in s) == 1.0


def test_distribution_is_letter_weighted() -> None:
    blocks = [detect_block(EN), detect_block(HI), detect_block(GU), detect_block("Paid")]
    primary, langs = distribution(blocks)
    letters = {b.language: b.letters for b in blocks[:3]}
    total = sum(b.letters for b in blocks)
    assert primary == max(letters, key=lambda k: letters[k])
    assert dict(langs) == {k: round(v / total, 4) for k, v in letters.items()}


def test_script_profile() -> None:
    assert [(r.script, r.letters) for r in runs("ab 12 कख, ગ")] == [
        ("Latn", 2),
        ("Deva", 2),
        ("Gujr", 1),
    ]
    assert runs("é")[0].letters == 2  # combining mark counts with its letter
    from collections import Counter

    assert dominant(Counter({"Latn": 2, "Deva": 2})) == "Deva"
    assert dominant(Counter()) == "Zyyy"


def test_provenance_components() -> None:
    c = components()
    assert c["script_profiler"] == "saarthi-script/1"
    d = c["language_detector"]
    assert (d["name"], d["version"], d["numpy"]) == ("py3langid", "0.4.0", "2.5.5")
    assert d["supported"] == ["en", "hi", "gu", "mr", "ne"]
    assert (d["min_letters"], d["min_confidence"], d["mixed_min_share"], d["min_coverage"]) == (
        20,
        0.5,
        0.2,
        0.5,
    )
    assert "not a probability" in d["score"]


def test_importing_helpers_does_not_load_the_model() -> None:
    """E2: the parent may import detect for is_mixed/distribution without loading numpy."""
    code = (
        "import sys; import app.language.detect as d; d.is_mixed(()); print('numpy' in sys.modules)"
    )
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert out.stdout.strip() == "False"


def test_deterministic_across_fresh_processes() -> None:
    code = (
        "import json; from app.language.detect import detect_block as d; "
        f"rows = [d(t).__dict__ for t in {[EN, HI, MR, NE, GU]!r}]; "
        "print(json.dumps(rows, ensure_ascii=False, default=str))"
    )
    outs = {
        subprocess.run(  # noqa: S603
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parents[1],
        ).stdout
        for _ in range(3)
    }
    assert len(outs) == 1
    assert json.loads(outs.pop())[1]["language"] == "hi"
