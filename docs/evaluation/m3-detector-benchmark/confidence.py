"""What py3langid 0.4.0's norm_probs score is, measured on the SYNTHETIC set.
Usage: python -I confidence.py benchset.json"""
import json
import sys
import unicodedata

from py3langid.langid import MODEL_FILE, LanguageIdentifier

FULL = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
DEVA = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
DEVA.set_languages(["hi", "mr", "ne"])
rows = json.load(open(sys.argv[1], encoding="utf-8"))["rows"]
long_deva = [r for r in rows if r["cat"] == "long" and r["expect"] in ("hi", "mr", "ne")]

print("1. Scores over the active candidate set sum to 1 (sum of rank())")
for r in long_deva[:3]:
    print(f"   full: {sum(p for _, p in FULL.rank(r['text'])):.6f}   restricted: {sum(p for _, p in DEVA.rank(r['text'])):.6f}")

print("2. Input with no n-gram features gives a uniform score")
for t in ["", "   "]:
    print(f"   {t!r}: full {FULL.classify(t)} ({len(FULL.nb_classes)} model columns, {len(FULL.labels)} labels;"
          f" 'sr' folds 2 columns: 2/{len(FULL.nb_classes)} = {2 / len(FULL.nb_classes):.6f}); restricted {DEVA.classify(t)}")

print("3. Restricting the candidate set renormalises, so the same text scores higher")
for r in long_deva:
    f = dict(FULL.rank(r["text"]))
    lab, p = DEVA.classify(r["text"])
    print(f"   truth {r['expect']}  restricted {lab} {p:.4f}  full-model score of {lab} {f[lab]:.4f}  full top {FULL.classify(r['text'])[0]}")

print("4. Score against length: prefixes of the long hi/mr/ne sentences by letter count")
def prefix(t, n):
    out, k = "", 0
    for ch in t:
        if unicodedata.category(ch)[0] in "LM":
            if k == n:
                break
            k += 1
        out += ch
    return out, k
points = []
for n in (5, 10, 15, 20, 25, 30, 40, 1000):
    accs, scores = 0, []
    for r in long_deva:
        t, k = prefix(r["text"], n)
        lab, p = DEVA.classify(t)
        points.append((k, p, lab == r["expect"]))
        accs += lab == r["expect"]
        scores.append(p)
    scores.sort()
    print(f"   <= {n:4d} letters: correct {accs}/{len(long_deva)}  score min {scores[0]:.3f} median {scores[len(scores) // 2]:.3f} max {scores[-1]:.3f}")

print("5. Accuracy above and below a threshold, over all prefixes in 4 (n = %d; not a calibration study)" % len(points))
for th in (0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
    above = [ok for _, p, ok in points if p >= th]
    below = [ok for _, p, ok in points if p < th]
    print(f"   threshold {th}: >= has {sum(above)}/{len(above)} correct; < has {sum(below)}/{len(below)} correct")
print("   the same, prefixes of >= 20 letters only")
for th in (0.4, 0.5, 0.6, 0.7):
    above = [ok for k, p, ok in points if k >= 20 and p >= th]
    below = [ok for k, p, ok in points if k >= 20 and p < th]
    print(f"   threshold {th}: >= has {sum(above)}/{len(above)} correct; < has {sum(below)}/{len(below)} correct")

print("6. Repeatability: 1000 calls on one input return the same float")
t = long_deva[0]["text"]
vals = {DEVA.classify(t)[1] for _ in range(1000)}
print(f"   distinct values: {len(vals)}")

print("7. Input handling inside py3langid: all-uppercase text is lowercased; text is NFC-normalised")
print(f"   'THE INVOICE MUST BE PAID WITHIN THIRTY DAYS' -> {FULL.classify('THE INVOICE MUST BE PAID WITHIN THIRTY DAYS')}")
