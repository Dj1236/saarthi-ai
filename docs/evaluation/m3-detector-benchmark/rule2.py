"""Variant B of the proposed M3 rule (see M3-PLAN §6). Block < 20 letters -> und. Latin letters
-> en and Gujarati letters -> gu by script (single candidate); a Latin run of >= 20 letters must
have 'en' as full-model top label, else it is unassigned (out-of-set Latin). All Devanagari
letters of the block are classified together among {hi, mr, ne} if >= 20, confidence = the
restricted posterior; < 0.5 -> unassigned. Shares by letters; mixed if >= 2 langs with share >= 0.2."""
import json
from collections import Counter, defaultdict
from py3langid.langid import LanguageIdentifier, MODEL_FILE
import unicodedata
def script(ch):
    if unicodedata.category(ch)[0] not in "LM": return None
    o = ord(ch)
    if 0x0900 <= o <= 0x097F or 0xA8E0 <= o <= 0xA8FF: return "devanagari"
    if 0x0A80 <= o <= 0x0AFF: return "gujarati"
    if o < 0x0250 and unicodedata.category(ch)[0] == "L": return "latin"
    return "other"
def runs(t):
    out, cur, buf, n = [], None, "", 0
    for ch in t:
        s = script(ch)
        if s and cur and s != cur:
            out.append((cur, buf, n)); buf, n = "", 0
        if s: cur = s; n += 1
        buf += ch
    if cur: out.append((cur, buf, n))
    return out
FULL = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
DEVA = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True); DEVA.set_languages(["hi", "mr", "ne"])
def block(t):
    rs = runs(t); letters = sum(n for _, _, n in rs)
    if letters < 20: return "und", None, [], False
    shares, conf = Counter(), {}
    deva = "".join(x for s, x, _ in rs if s == "devanagari"); nd = sum(n for s, _, n in rs if s == "devanagari")
    for s, x, n in rs:
        if s == "gujarati": shares["gu"] += n; conf.setdefault("gu", None)
        elif s == "latin":
            if n >= 20:
                l, p = FULL.classify(x)
                if l != "en": continue
                conf["en"] = max(conf.get("en") or 0, p)
            shares["en"] += n; conf.setdefault("en", None)
    if nd >= 20:
        l, p = DEVA.classify(deva)
        if p >= 0.5: shares[l] += nd; conf[l] = round(p, 3)
    tot = sum(shares.values())
    if not tot: return "und", None, [], False
    langs = sorted(((l, round(c / tot, 4)) for l, c in shares.items()), key=lambda x: (-x[1], x[0]))
    return langs[0][0], conf.get(langs[0][0]), langs, sum(1 for _, s in langs if s >= 0.2) >= 2
rows = json.load(open("benchset.json"))["rows"]
by = defaultdict(list)
for r in rows: by[r["cat"]].append((r, block(r["text"])))
for c, xs in by.items():
    ok = 0
    for r, (l, p, langs, mixed) in xs:
        exp = r["expect"]
        good = (l == exp) if c == "long" else (set(x for x, _ in langs) == set(exp.split("+")) and mixed) if c == "mixed" else (l == "und")
        ok += good
        if not good or c == "mixed": print("   ", "OK " if good else "BAD", c, exp, "->", l, p, langs, "MIXED" if mixed else "")
    print(f"== {c}: correct {ok}/{len(xs)}")
