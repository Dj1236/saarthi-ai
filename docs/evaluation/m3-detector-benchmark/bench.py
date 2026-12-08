"""Run one detector over benchset.json in a fresh process. Usage: bench.py <adapter> <out.json>"""
import json, os, resource, statistics, sys, time, unicodedata
import psutil
PROC = psutil.Process()
def rss(): return PROC.memory_info().rss
def peak():  # ru_maxrss: bytes on macOS, KiB on Linux
    m = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return m if sys.platform == "darwin" else m * 1024
adapter, out = sys.argv[1], sys.argv[2]
rows = json.load(open(os.path.join(os.path.dirname(__file__), "benchset.json")))["rows"]
CANDS = ["en", "hi", "gu", "mr", "ne"]

def script_profile(t):
    c = {"latin": 0, "devanagari": 0, "gujarati": 0, "other": 0}
    for ch in t:
        cat = unicodedata.category(ch)
        if not (cat[0] in "LM"): continue
        o = ord(ch)
        if 0x0900 <= o <= 0x097F or 0xA8E0 <= o <= 0xA8FF: c["devanagari"] += 1
        elif 0x0A80 <= o <= 0x0AFF: c["gujarati"] += 1
        elif o < 0x0250 and cat[0] == "L": c["latin"] += 1
        else: c["other"] += 1
    return c
SCRIPT_CANDS = {"latin": ["en"], "devanagari": ["hi", "mr", "ne"], "gujarati": ["gu"]}

base = rss(); t0 = time.perf_counter()
if adapter == "py3langid":
    from py3langid.langid import LanguageIdentifier, MODEL_FILE
    imported = rss()
    full = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
    restricted = {}
    for key, ls in {"all5": CANDS, "deva": ["hi", "mr", "ne"]}.items():
        restricted[key] = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
        restricted[key].set_languages(ls)
    full.classify("warm up text")
    def raw(t):
        l, p = full.classify(t); return l, float(p), full.rank(t)[:3]
    def among(t, ls):
        if ls == ["hi", "mr", "ne"]: l, p = restricted["deva"].classify(t)
        else: l, p = restricted["all5"].classify(t)
        return (l, float(p)) if l in ls else (ls[0], 1.0)
    version = "0.4.0"
elif adapter == "pycld2":
    import pycld2
    imported = rss()
    pycld2.detect("warm up text")
    def raw(t):
        try:
            ok, _, det = pycld2.detect(t, bestEffort=True)
        except Exception as e:
            return "error:" + type(e).__name__, None, []
        top = det[0]
        return top[1], (top[2] / 100.0), [(d[1], d[2]) for d in det] + [("reliable", ok)]
    def among(t, ls):
        try:
            ok, _, det = pycld2.detect(t, bestEffort=True)
        except Exception:
            return "und", None
        hits = [(d[1], d[2] / 100.0) for d in det if d[1] in ls]
        return max(hits, key=lambda x: x[1]) if hits and ok else ("und", None)
    version = "0.42"
elif adapter == "langdetect":
    from langdetect import DetectorFactory, detect_langs
    from langdetect.lang_detect_exception import LangDetectException
    DetectorFactory.seed = 0
    imported = rss()
    detect_langs("warm up text")
    def raw(t):
        try:
            r = detect_langs(t)
        except LangDetectException:
            return "und", None, []
        return r[0].lang, r[0].prob, [(x.lang, round(x.prob, 3)) for x in r[:3]]
    def among(t, ls):
        try:
            r = [x for x in detect_langs(t) if x.lang in ls]
        except LangDetectException:
            return "und", None
        if not r: return "und", None
        s = sum(x.prob for x in r); return r[0].lang, r[0].prob / s
    version = "1.0.9"
load_s = time.perf_counter() - t0
loaded = rss()

def system(t):
    """Proposed M3 rule: script profile -> candidates -> detector; FR-LANG-3 abstention."""
    sp = script_profile(t); letters = sum(sp.values())
    if letters < 20: return "und", None, "lt20"
    dom = max(sp, key=sp.get)
    if dom == "other" or sp[dom] / letters < 0.5: return "und", None, "script"
    l, p = among(t, SCRIPT_CANDS[dom])
    if l == "und" or (p is not None and p < 0.5): return "und", p, "lowconf"
    return l, p, "ok"

results = []
for r in rows:
    l, p, top = raw(r["text"]); s = system(r["text"])
    results.append({"id": r["id"], "raw": l, "raw_p": p, "raw_top": [list(map(str, x)) if isinstance(x, tuple) else x for x in top],
                    "sys": s[0], "sys_p": s[1], "sys_why": s[2], "letters": sum(script_profile(r["text"]).values())})
lat_raw, lat_sys = [], []
for _ in range(20):
    for r in rows:
        a = time.perf_counter(); raw(r["text"]); lat_raw.append(time.perf_counter() - a)
        a = time.perf_counter(); system(r["text"]); lat_sys.append(time.perf_counter() - a)
def pct(xs, q): xs = sorted(xs); return xs[min(len(xs) - 1, int(q * len(xs)))]
json.dump({"adapter": adapter, "version": version, "python": sys.version.split()[0], "platform": sys.platform,
           "rss_baseline_mib": base / 2**20, "rss_after_import_mib": imported / 2**20,
           "rss_after_load_mib": loaded / 2**20, "peak_mib": peak() / 2**20,
           "load_seconds": load_s,
           "latency_raw_ms": {"median": statistics.median(lat_raw) * 1e3, "p95": pct(lat_raw, .95) * 1e3, "max": max(lat_raw) * 1e3},
           "latency_sys_ms": {"median": statistics.median(lat_sys) * 1e3, "p95": pct(lat_sys, .95) * 1e3, "max": max(lat_sys) * 1e3},
           "results": results}, open(out, "w"), ensure_ascii=False, indent=1)
print(adapter, "ok")
