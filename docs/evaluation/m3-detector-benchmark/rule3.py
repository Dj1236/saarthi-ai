"""Rule C: the M3-PLAN rev 3 per-block rule (§5.2), prototyped for the benchmark only.
Changes from rule B (rule2.py):
  - E5 skip uses M2's control-character definition (C0 except \\t \\n \\r, DEL, C1).
  - Devanagari pool (>= 20 letters) must get a full-model top label in {hi, mr, ne}, else its
    letters stay unassigned (unsupported Devanagari language, e.g. sa or gom).
  - Shares are over ALL letters of the block, so they sum to <= 1; the remainder is unassigned.
  - A block gets a language only if assigned letters cover >= MIN_COVERAGE (0.5) of its letters.
  - Script is reported as an ISO 15924 code from a small block-range table.
Usage: python -I rule3.py benchset.json supplement.json"""
import json
import sys
import unicodedata
from collections import Counter, defaultdict

from py3langid.langid import MODEL_FILE, LanguageIdentifier

MIN_LETTERS, MIN_CONFIDENCE, MIXED_MIN_SHARE, MIN_COVERAGE = 20, 0.5, 0.20, 0.5
SUPPORTED = ["en", "hi", "gu", "mr", "ne"]
DEVA_SET = {"hi", "mr", "ne"}
RANGES = [("Deva", 0x0900, 0x097F), ("Deva", 0xA8E0, 0xA8FF), ("Beng", 0x0980, 0x09FF),
          ("Guru", 0x0A00, 0x0A7F), ("Gujr", 0x0A80, 0x0AFF), ("Orya", 0x0B00, 0x0B7F),
          ("Taml", 0x0B80, 0x0BFF), ("Telu", 0x0C00, 0x0C7F), ("Knda", 0x0C80, 0x0CFF),
          ("Mlym", 0x0D00, 0x0D7F), ("Arab", 0x0600, 0x06FF), ("Cyrl", 0x0400, 0x04FF),
          ("Grek", 0x0370, 0x03FF), ("Hani", 0x4E00, 0x9FFF)]


def is_control(ch):  # same definition as backend/app/parsers/quality.py::_is_control
    cp = ord(ch)
    return (cp < 0x20 and ch not in "\t\n\r") or 0x7F <= cp <= 0x9F


def script_of(ch, prev):
    cat = unicodedata.category(ch)
    if cat[0] not in "LM":
        return None
    cp = ord(ch)
    if cat[0] == "M" and 0x0300 <= cp <= 0x036F:
        return prev or "Zzzz"  # inherited combining mark joins the previous letter's script
    if cat[0] == "L" and (cp < 0x0250 or 0x1E00 <= cp <= 0x1EFF):
        return "Latn"
    for name, lo, hi in RANGES:
        if lo <= cp <= hi:
            return name
    return "Zzzz"


def runs(t):
    out, cur, buf, n = [], None, "", 0
    for ch in t:
        s = script_of(ch, cur)
        if s and cur and s != cur:
            out.append((cur, buf, n))
            buf, n = "", 0
        if s:
            cur, n = s, n + 1
        buf += ch
    if cur:
        out.append((cur, buf, n))
    return out


FULL = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)  # the only model instance


def deva_classify(text):
    """-> (full-model top label, best of {hi, mr, ne}, its score renormalised over {hi, mr, ne}).
    Equal to set_languages(['hi', 'mr', 'ne']) + classify(), without loading a second model."""
    ranked = FULL.rank(text)
    sub = {k: v for k, v in ranked if k in DEVA_SET}
    total = sum(sub.values())
    if total <= 0:
        return ranked[0][0], None, 0.0
    lab = max(sorted(sub), key=lambda k: sub[k])
    return ranked[0][0], lab, sub[lab] / total


def block(t):
    """-> dict(language, confidence, languages, is_mixed, script, skipped)."""
    rs = runs(t)
    per_script = Counter()
    for s, _, n in rs:
        per_script[s] += n
    letters = sum(per_script.values())
    order = ["Deva", "Gujr", "Latn"]
    script = (min(per_script, key=lambda s: (-per_script[s], order.index(s) if s in order else 9, s))
              if per_script else "Zyyy")
    res = {"language": "und", "confidence": None, "languages": [], "is_mixed": False,
           "script": script, "skipped": False}
    if any(is_control(c) for c in t):
        res["skipped"] = True
        return res
    if letters < MIN_LETTERS:
        return res
    assigned, conf = Counter(), {}
    for s, x, n in rs:
        if s == "Gujr":
            assigned["gu"] += n
        elif s == "Latn":
            if n >= MIN_LETTERS:
                lab, p = FULL.classify(x)
                if lab != "en":
                    continue
                conf["en"] = max(conf.get("en") or 0.0, p)
            assigned["en"] += n
    nd = per_script["Deva"]
    if nd >= MIN_LETTERS:
        deva = "".join(x for s, x, _ in rs if s == "Deva")
        top, lab, p = deva_classify(deva)
        if top in DEVA_SET:
            if p >= MIN_CONFIDENCE:
                assigned[lab] += nd
                conf[lab] = round(p, 4)
    langs = sorted(((k, round(v / letters, 4)) for k, v in assigned.items()), key=lambda x: (-x[1], x[0]))
    res["languages"] = langs
    res["is_mixed"] = sum(1 for _, sh in langs if sh >= MIXED_MIN_SHARE) >= 2
    if langs and sum(assigned.values()) / letters >= MIN_COVERAGE:
        res["language"] = langs[0][0]
        res["confidence"] = conf.get(langs[0][0])
    return res


def truth(r):
    """Single-label truth for the confusion matrix: a supported code, or 'und'."""
    e = r["expect"]
    return e if e in SUPPORTED else "und"


def correct(r, out):
    c, e = r["cat"], r["expect"]
    if c == "mixed":
        return {k for k, _ in out["languages"]} == set(e.split("+")) and out["is_mixed"]
    if e == "en+unassigned":
        return out["language"] == "en" and [k for k, _ in out["languages"]] == ["en"] and \
            sum(s for _, s in out["languages"]) < 1
    if e == "hi|mr|ne" or c == "short":  # SPEC FR-LANG-3: < 20 letters is und
        return out["language"] == "und"
    return out["language"] == e


def main():
    rows = []
    for path in sys.argv[1:]:
        rows += json.load(open(path, encoding="utf-8"))["rows"]
    by = defaultdict(list)
    for r in rows:
        out = block(r["text"])
        ok = correct(r, out)
        by[r["cat"]].append(ok)
        if not ok or r["cat"] in ("mixed", "mixed_unsupported", "unsupported_devanagari", "mojibake"):
            print(f"  {'OK ' if ok else 'BAD'} {r['id']} {r['cat']} expect={r['expect']} note={r.get('note', r.get('true_lang', ''))}"
                  f" -> {out['language']} conf={out['confidence']} {out['languages']} mixed={out['is_mixed']}"
                  f" script={out['script']} skipped={out['skipped']}")
    print("\n== correct by category")
    for c, oks in by.items():
        print(f"  {c:24s} {sum(oks)}/{len(oks)}")

    # Single-label metrics over every non-mixed row (mixed rows have two truths).
    single = [r for r in rows if r["cat"] not in ("mixed", "mixed_unsupported")]
    labels = SUPPORTED + ["und"]
    cm = {t: Counter() for t in labels}
    for r in single:
        cm[truth(r)][block(r["text"])["language"]] += 1
    print(f"\n== confusion matrix (rows = truth, cols = predicted), n = {len(single)} single-label rows")
    print("  " + " ".join(f"{x:>5s}" for x in ["truth"] + labels))
    for t in labels:
        print("  " + f"{t:>5s} " + " ".join(f"{cm[t][p]:5d}" for p in labels))
    print("\n== per language (precision = correct / predicted, recall = correct / truth)")
    for lang in SUPPORTED:
        tp = cm[lang][lang]
        pred = sum(cm[t][lang] for t in labels)
        tru = sum(cm[lang].values())
        print(f"  {lang}: precision {tp}/{pred}  recall {tp}/{tru}")
    supported_rows = [r for r in single if truth(r) in SUPPORTED]
    answered = [r for r in supported_rows if block(r["text"])["language"] != "und"]
    acc = sum(block(r["text"])["language"] == truth(r) for r in answered)
    print(f"\n== supported-truth rows: {len(supported_rows)}; answered (not und) {len(answered)}; "
          f"abstained {len(supported_rows) - len(answered)}; accuracy among answered {acc}/{len(answered)}")
    und_rows = [r for r in single if truth(r) == "und"]
    print(f"== und-truth rows: {len(und_rows)}; correctly und {cm['und']['und']}; "
          f"wrongly given a supported label {len(und_rows) - cm['und']['und']}")



if __name__ == "__main__":
    main()
