"""SYNTHETIC M3 language evaluation set (docs/M3-PLAN.md §7).

Writes ``data/evaluation/language/dataset.json`` and the review sheet ``REVIEW.md``. Labels
are known by construction. Every row was written by the AI assistant and is NOT REVIEWED by
a native or competent speaker (owner decision P-7). The registers (forms, letters, notices,
lists, tables) differ from the detector benchmark, which is not reused here.

Deterministic: a fixed seed and sorted, ASCII-escaped-free JSON, so regeneration is
byte-identical (tested). Run from the repo root:
    uv run --project backend python scripts/eval/gen_lang_dataset.py
"""

from __future__ import annotations

import hashlib
import json
import random
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "evaluation" / "language"
VERSION = "saarthi-lang-eval/1"
SEED = 20261209

SENTENCES: dict[str, list[str]] = {
    "en": [
        "Please submit the completed application form at the ward office before Friday.",
        "The water supply will remain suspended on Sunday for pipeline maintenance work.",
        "Dear Sir, I am writing to request a copy of my property tax receipt.",
        "Applicants must attach a passport size photograph and proof of address.",
        "The annual general meeting of the society will be held in the community hall.",
        "Students should collect their examination hall tickets from the school office.",
        "Payment received with thanks against the electricity bill for the month of June.",
        "Kindly update your mobile number in the bank records to receive alerts.",
        "The library will stay closed on public holidays and on the second Saturday.",
        "Your complaint has been registered and an officer will visit within three days.",
        "Residents are requested to keep dry waste and wet waste in separate bins.",
        "Item description, quantity and unit price are listed in the table below.",
    ],
    "hi": [
        "कृपया भरा हुआ आवेदन पत्र शुक्रवार से पहले वार्ड कार्यालय में जमा करें।",
        "पाइपलाइन की मरम्मत के कारण रविवार को पानी की आपूर्ति बंद रहेगी।",
        "महोदय, मैं अपनी संपत्ति कर की रसीद की प्रति के लिए अनुरोध कर रहा हूँ।",
        "आवेदकों को पासपोर्ट आकार का फोटो और पते का प्रमाण संलग्न करना होगा।",
        "सोसायटी की वार्षिक आम बैठक सामुदायिक भवन में आयोजित की जाएगी।",
        "छात्र अपने परीक्षा प्रवेश पत्र विद्यालय कार्यालय से प्राप्त करें।",
        "जून महीने के बिजली बिल का भुगतान धन्यवाद सहित प्राप्त हुआ।",
        "अलर्ट पाने के लिए कृपया बैंक में अपना मोबाइल नंबर अपडेट कराएँ।",
        "पुस्तकालय सार्वजनिक छुट्टियों और दूसरे शनिवार को बंद रहेगा।",
        "आपकी शिकायत दर्ज कर ली गई है और तीन दिनों में अधिकारी आएँगे।",
        "निवासियों से अनुरोध है कि सूखा और गीला कचरा अलग डिब्बों में रखें।",
        "नीचे दी गई तालिका में वस्तु का विवरण, मात्रा और दर दी गई है।",
    ],
    "mr": [
        "कृपया भरलेला अर्ज शुक्रवारपूर्वी प्रभाग कार्यालयात जमा करावा.",
        "जलवाहिनीच्या दुरुस्तीमुळे रविवारी पाणीपुरवठा बंद राहील.",
        "महोदय, मला माझ्या मालमत्ता कराच्या पावतीची प्रत हवी आहे.",
        "अर्जदारांनी पासपोर्ट आकाराचे छायाचित्र आणि पत्त्याचा पुरावा जोडावा.",
        "संस्थेची वार्षिक सर्वसाधारण सभा समाज मंदिरात होणार आहे.",
        "विद्यार्थ्यांनी आपली परीक्षा प्रवेशपत्रे शाळेच्या कार्यालयातून घ्यावीत.",
        "जून महिन्याच्या वीज बिलाची रक्कम आभारपूर्वक मिळाली आहे.",
        "सूचना मिळवण्यासाठी कृपया बँकेत आपला मोबाईल क्रमांक अद्ययावत करा.",
        "सार्वजनिक सुट्ट्यांच्या दिवशी आणि दुसऱ्या शनिवारी ग्रंथालय बंद राहील.",
        "तुमची तक्रार नोंदवली गेली असून तीन दिवसांत अधिकारी भेट देतील.",
        "रहिवाशांनी सुका कचरा आणि ओला कचरा वेगवेगळ्या डब्यांत ठेवावा.",
        "खालील तक्त्यात वस्तूचे वर्णन, नग आणि दर दिले आहेत.",
    ],
    "ne": [
        "कृपया भरिएको निवेदन फाराम शुक्रबारभन्दा अगाडि वडा कार्यालयमा बुझाउनुहोला।",
        "पाइपलाइन मर्मतका कारण आइतबार खानेपानी वितरण बन्द रहनेछ।",
        "महोदय, म मेरो सम्पत्ति करको रसिदको प्रतिलिपि माग गर्दैछु।",
        "निवेदकले राहदानी आकारको फोटो र ठेगानाको प्रमाण संलग्न गर्नुपर्नेछ।",
        "संस्थाको वार्षिक साधारण सभा सामुदायिक भवनमा हुनेछ।",
        "विद्यार्थीहरूले आफ्नो परीक्षा प्रवेशपत्र विद्यालयको कार्यालयबाट लिनुहोस्।",
        "असार महिनाको बिजुली बिलको भुक्तानी धन्यवादसहित प्राप्त भयो।",
        "सूचना पाउन कृपया बैंकमा आफ्नो मोबाइल नम्बर अद्यावधिक गर्नुहोस्।",
        "सार्वजनिक बिदा र दोस्रो शनिबार पुस्तकालय बन्द रहनेछ।",
        "तपाईंको उजुरी दर्ता भएको छ र तीन दिनभित्र अधिकारी आउनुहुनेछ।",
        "बासिन्दाहरूलाई सुक्खा र कुहिने फोहोर छुट्टाछुट्टै भाँडामा राख्न अनुरोध छ।",
        "तलको तालिकामा सामानको विवरण, परिमाण र दर दिइएको छ।",
    ],
    "gu": [
        "કૃપા કરીને ભરેલું અરજીપત્રક શુક્રવાર પહેલાં વોર્ડ કચેરીમાં જમા કરાવો.",
        "પાઇપલાઇનના સમારકામને કારણે રવિવારે પાણી પુરવઠો બંધ રહેશે.",
        "સાહેબ, મને મારી મિલકત વેરાની પહોંચની નકલ જોઈએ છે.",
        "અરજદારોએ પાસપોર્ટ સાઇઝનો ફોટો અને સરનામાનો પુરાવો જોડવાનો રહેશે.",
        "મંડળની વાર્ષિક સામાન્ય સભા સમાજ ભવનમાં યોજાશે.",
        "વિદ્યાર્થીઓએ પોતાની પરીક્ષા પ્રવેશપત્રિકા શાળાની કચેરીમાંથી મેળવવી.",
        "જૂન મહિનાના વીજળી બિલની ચુકવણી આભાર સહ મળી છે.",
        "સૂચનાઓ મેળવવા માટે કૃપા કરીને બેંકમાં તમારો મોબાઇલ નંબર અપડેટ કરો.",
        "જાહેર રજાઓ અને બીજા શનિવારે પુસ્તકાલય બંધ રહેશે.",
        "તમારી ફરિયાદ નોંધાઈ ગઈ છે અને ત્રણ દિવસમાં અધિકારી મુલાકાત લેશે.",
        "રહેવાસીઓને સૂકો અને ભીનો કચરો અલગ ડબ્બામાં રાખવા વિનંતી છે.",
        "નીચેના કોષ્ટકમાં વસ્તુનું વર્ણન, જથ્થો અને ભાવ આપેલા છે.",
    ],
}

UNSUPPORTED: dict[str, list[str]] = {
    "bn": [
        "অনুগ্রহ করে শুক্রবারের আগে পূরণ করা আবেদনপত্র জমা দিন।",
        "রবিবার জল সরবরাহ বন্ধ থাকবে।",
        "আপনার অভিযোগ নথিভুক্ত করা হয়েছে।",
        "গ্রন্থাগার সরকারি ছুটির দিনে বন্ধ থাকবে।",
    ],
    "ta": [
        "தயவுசெய்து வெள்ளிக்கிழமைக்கு முன் விண்ணப்பத்தை சமர்ப்பிக்கவும்.",
        "ஞாயிற்றுக்கிழமை குடிநீர் விநியோகம் நிறுத்தப்படும்.",
        "உங்கள் புகார் பதிவு செய்யப்பட்டுள்ளது.",
        "பொது விடுமுறை நாட்களில் நூலகம் மூடப்படும்.",
    ],
    "pa": [
        "ਕਿਰਪਾ ਕਰਕੇ ਸ਼ੁੱਕਰਵਾਰ ਤੋਂ ਪਹਿਲਾਂ ਅਰਜ਼ੀ ਜਮ੍ਹਾਂ ਕਰੋ।",
        "ਐਤਵਾਰ ਨੂੰ ਪਾਣੀ ਦੀ ਸਪਲਾਈ ਬੰਦ ਰਹੇਗੀ।",
        "ਤੁਹਾਡੀ ਸ਼ਿਕਾਇਤ ਦਰਜ ਕਰ ਲਈ ਗਈ ਹੈ।",
        "ਸਰਕਾਰੀ ਛੁੱਟੀਆਂ ਨੂੰ ਲਾਇਬ੍ਰੇਰੀ ਬੰਦ ਰਹੇਗੀ।",
    ],
    "ur": [
        "براہ کرم جمعہ سے پہلے درخواست فارم جمع کروائیں۔",
        "اتوار کو پانی کی فراہمی بند رہے گی۔",
        "آپ کی شکایت درج کر لی گئی ہے۔",
        "سرکاری چھٹیوں پر لائبریری بند رہے گی۔",
    ],
    "te": [
        "దయచేసి శుక్రవారం లోపు దరఖాస్తు సమర్పించండి.",
        "ఆదివారం నీటి సరఫరా నిలిపివేయబడుతుంది.",
        "మీ ఫిర్యాదు నమోదు చేయబడింది.",
        "ప్రభుత్వ సెలవు దినాల్లో గ్రంథాలయం మూసివేయబడుతుంది.",
    ],
    "fr": [
        "Veuillez déposer le formulaire de demande avant vendredi au bureau.",
        "La distribution d'eau sera interrompue dimanche pour des travaux.",
        "Votre réclamation a été enregistrée et un agent passera bientôt.",
        "La bibliothèque sera fermée les jours fériés et le deuxième samedi.",
        "Merci de joindre une photo d'identité et un justificatif de domicile.",
    ],
    "es": [
        "Por favor entregue el formulario de solicitud antes del viernes.",
        "El suministro de agua se suspenderá el domingo por mantenimiento.",
        "Su queja ha sido registrada y un funcionario la visitará pronto.",
        "La biblioteca permanecerá cerrada los días festivos y el segundo sábado.",
        "Adjunte una fotografía reciente y un comprobante de domicilio.",
    ],
}

OTHER_DEVANAGARI: dict[str, list[str]] = {
    "sa": [
        "सर्वे भवन्तु सुखिनः सर्वे सन्तु निरामयाः।",
        "विद्या ददाति विनयं विनयाद् याति पात्रताम्।",
        "अस्माकं विद्यालये वार्षिकोत्सवः आगामिनि मासे भविष्यति।",
    ],
    "gom": [
        "उपकार करून शुक्रारा आदीं अर्ज वॉर्ड कार्यालयांत दियात.",
        "आयतारा उदकाचो पुरवण बंद उरतलो.",
        "तुमची तक्रार नोंद केल्या आनी तीन दिसांनी अधिकारी येतलो.",
    ],
    "bho": [
        "रउआ आपन अरजी शुक्रवार से पहिले जमा कर दीं।",
        "एतवार के पानी के सप्लाई बंद रही।",
    ],
    "mai": [
        "अहाँ अपन आवेदन शुक्र दिन सँ पहिने जमा करू।",
        "रवि दिन पानिक आपूर्ति बन्द रहत।",
    ],
}
KNOWN_LIMIT = {"bho", "mai"}  # M3-PLAN P-6: often labelled hi; disclosed, not solved

SHARED_DEVANAGARI = [
    "सरकार", "विद्यालय", "कार्यालय", "समाचार", "परीक्षा", "प्रमाणपत्र", "आवेदन", "अधिकारी",
    "समिति", "विवरण", "संपर्क", "सूचना", "विभाग", "योजना", "निर्माण", "विकास", "शिक्षा",
    "स्वास्थ्य", "प्रशासन", "प्रमाण",
]

DIGITS_SYMBOLS = [
    "12/03/2026", "१२/०३/२०२६", "૧૨/૦૩/૨૦૨૬", "₹ 1,250.00", "₹ १,२५०.००", "₹ ૧,૨૫૦.૦૦",
    "2026-03-14", "+91 98765 43210", "४५६७८९", "૪૫૬૭૮૯", "1234567890", "— • — • —",
    "%%% ### @@@", "(1) (2) (3)", "* * *",
]
EMPTY = ["", " ", "\t\n", "\u00a0", "\u200b\u00a0 "]

CODE_MIXED_SHORT = [
    ("Total", "राशि"), ("Bill No.", "बिल"), ("Name", "नाम"), ("Date", "તારીખ"),
    ("Amount", "રકમ"), ("Address", "पत्ता"), ("Phone", "फोन"), ("Signature", "सही"),
    ("Office", "कार्यालय"), ("Ward", "वडा"), ("Tax", "कर"), ("Receipt", "રસીદ"),
    ("Form", "अर्ज"), ("Fee", "शुल्क"), ("Rate", "દર"), ("Item", "वस्तु"),
    ("Notice", "सूचना"), ("Due", "बाकी"), ("Paid", "भुक्तानी"), ("City", "શહેર"),
]

PAIRS = [("en", "hi"), ("en", "gu"), ("en", "mr"), ("en", "ne"), ("hi", "gu")]


def letters(text: str) -> int:
    return sum(1 for c in text if unicodedata.category(c)[0] in "LM")


def _prefixes(sentence: str) -> list[str]:
    words = sentence.rstrip("।.").split()
    return [" ".join(words[:n]) for n in range(1, len(words) + 1)]


def build() -> list[dict[str, object]]:
    rng = random.Random(SEED)
    rows: list[dict[str, object]] = []

    def add(category: str, text: str, truth: str | None, **extra: object) -> None:
        rows.append(
            {
                "id": f"{category}-{sum(1 for r in rows if r['category'] == category) + 1:03d}",
                "category": category,
                "text": text,
                "truth": truth,
                "letters": letters(text),
                **extra,
            }
        )

    for lang, bank in SENTENCES.items():
        seen: set[str] = set()
        while len(seen) < 30:  # long: >= 50 letters
            text = " ".join(rng.sample(bank, rng.choice([2, 3])))
            if letters(text) >= 50 and text not in seen:
                seen.add(text)
                add("long", text, lang, language=lang)
        medium = sorted({p for s in bank for p in _prefixes(s) if 20 <= letters(p) <= 49})
        for text in rng.sample(medium, 20):
            add("medium", text, lang, language=lang)
        short = sorted({p for s in bank for p in _prefixes(s) if 1 <= letters(p) < 20})
        for text in rng.sample(short, 10):
            add("short", text, "und", language=lang)

    for a, b in PAIRS:
        for _ in range(10):
            parts = [(a, rng.choice(SENTENCES[a])), (b, rng.choice(SENTENCES[b]))]
            rng.shuffle(parts)
            total = sum(letters(t) for _, t in parts)
            shares = {code: round(letters(t) / total, 4) for code, t in parts}
            top = max(sorted(shares), key=lambda k: shares[k])
            add("mixed", " ".join(t for _, t in parts), top, pair=f"{a}+{b}", shares=shares)
    for en, other in CODE_MIXED_SHORT:
        add("code_mixed_short", f"{en} {other}", "und")

    for i in range(20):
        words = rng.sample(SHARED_DEVANAGARI, 2 + i % 3)
        add("ambiguous_devanagari", ", ".join(words), None)

    for text in DIGITS_SYMBOLS:
        add("digits_symbols", text, "und")
    for text in EMPTY:
        add("empty", text, "und")
    for lang, bank in UNSUPPORTED.items():
        for text in bank:
            add("unsupported", text, "und", language=lang)
    for lang, bank in OTHER_DEVANAGARI.items():
        for text in bank:
            add("unsupported_devanagari", text, "und", language=lang,
                known_limit=lang in KNOWN_LIMIT)

    majority = [("en", "bn"), ("hi", "ta"), ("gu", "ur"), ("en", "te"), ("mr", "pa")]
    for sup, uns in majority:  # supported majority: label by coverage
        text = f"{' '.join(SENTENCES[sup][:2])} {UNSUPPORTED[uns][1]}"
        add("mixed_unsupported", text, sup, majority=sup)
    for sup, uns in majority:  # unsupported majority: und
        text = f"{' '.join(UNSUPPORTED[uns][:3])} {_prefixes(SENTENCES[sup][0])[1]}"
        add("mixed_unsupported", text, "und", majority=uns)

    base = {lang: bank[3] for lang, bank in SENTENCES.items()}
    for text in base.values():  # U+0000 interleaved (unmapped PDF glyphs): skipped
        add("corrupted", "\x00".join(text), "und", kind="nul_interleaved")
    for lang in ("en", "hi", "gu", "mr"):
        add("corrupted", base[lang].replace(" ", " \x85", 2), "und", kind="c1")
    for lang in ("en", "hi", "ne"):
        add("corrupted", base[lang] + "\x7f", "und", kind="del")
    for lang in ("hi", "gu", "mr"):
        add("corrupted", base[lang].encode().decode("cp1252", errors="replace"), "und",
            kind="mojibake_cp1252")
    for lang in ("hi", "gu"):
        add("corrupted", base[lang].encode().decode("latin-1"), "und", kind="mojibake_latin1")
    for lang in ("hi", "gu", "mr", "en"):
        text = SENTENCES[lang][5]
        add("corrupted", text[:10] + "\ufffd" + text[11:], lang, kind="replacement_char")
    for i in range(4):
        noise = "".join(rng.choice("#@%&*+=~^|<>0123456789") for _ in range(30 + i * 7))
        add("corrupted", noise, "und", kind="symbol_noise")

    reviewable = {"mr", "ne"}
    hi_gu = [r for r in rows if r.get("language") in ("hi", "gu")]
    sampled = {r["id"] for r in rng.sample(hi_gu, -(-len(hi_gu) // 5))}  # >= 20%
    for r in rows:
        r["review"] = "NOT REVIEWED"
        r["needs_review"] = (
            r.get("language") in reviewable
            or r["category"] in ("ambiguous_devanagari", "unsupported_devanagari")
            or r["id"] in sampled
            or (r["category"] == "mixed" and any(c in reviewable for c in r["shares"]))  # type: ignore[union-attr]
        )
    return rows


def render(rows: list[dict[str, object]]) -> str:
    doc = {
        "_note": "SYNTHETIC. Labels known by construction. NOT REVIEWED by any native or"
        " competent speaker (M3-PLAN P-7). Results on this set are preliminary.",
        "version": VERSION,
        "seed": SEED,
        "rows": rows,
    }
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"


def review_sheet(rows: list[dict[str, object]], sha: str) -> str:
    lines = [
        "# Ground-truth review sheet (M3 language evaluation set)",
        "",
        "**Status: NOT REVIEWED.** Every row was written by the AI assistant. No native or"
        " competent speaker has checked any of them (M3-PLAN P-7). Results on this set are"
        " reported as SYNTHETIC, unreviewed and preliminary.",
        "",
        f"Generated by `scripts/eval/gen_lang_dataset.py` from `dataset.json` (`{VERSION}`,"
        f" SHA-256 `{sha}`). Do not mark a row as reviewed unless a reviewer actually"
        " checked it. Corrections go into the generator; the set and results are then"
        " regenerated, never edited by hand.",
        "",
        "Rows listed (M3-PLAN §7): every Marathi, Nepali, ambiguous and other-Devanagari row,"
        " every mixed row with mr or ne, and a seeded 20% of the Hindi and Gujarati rows."
        " Answer **Y** (correct as written), **N** (wrong label or unnatural text) or **?**.",
        "",
        "| Reviewer | Languages | Stated competence | Date |",
        "|---|---|---|---|",
        "| | | | |",
        "",
        "| id | label | text | Y/N/? | correction |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        if r["needs_review"]:
            label = r.get("language") or r.get("pair") or "ambiguous"
            text = str(r["text"]).replace("|", "\\|")
            lines.append(f"| {r['id']} | {label} | {text} | | |")
    return "\n".join(lines) + "\n"


def main() -> None:
    rows = build()
    data = render(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "dataset.json").write_text(data, encoding="utf-8")
    sha = hashlib.sha256(data.encode()).hexdigest()
    (OUT / "REVIEW.md").write_text(review_sheet(rows, sha), encoding="utf-8")
    print(f"wrote {len(rows)} rows; sha256 {sha}")


if __name__ == "__main__":
    main()
