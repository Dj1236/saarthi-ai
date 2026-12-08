import json, statistics, sys
from collections import Counter, defaultdict
rows = {r["id"]: r for r in json.load(open("benchset.json"))["rows"]}
C5 = ["en", "hi", "gu", "mr", "ne"]
def lab(x): return x if x in C5 or x == "und" else "other"
report = {}
for a in ["py3langid", "pycld2", "langdetect"]:
    runs = [json.load(open(f"results/out-{a}-{i}.json")) for i in (1, 2, 3)]
    det = all([(x["raw"], x["sys"]) for x in r["results"]] == [(x["raw"], x["sys"]) for x in runs[0]["results"]] for r in runs)
    med = lambda k: statistics.median(r[k] for r in runs)
    res = {x["id"]: x for x in runs[0]["results"]}
    print(f"\n######## {a} {runs[0]['version']}  deterministic across 3 processes: {det}")
    print("RSS MiB  baseline %.1f  after import %.1f  after load %.1f  peak %.1f  => added at load %.1f, peak-baseline %.1f" % (
        med("rss_baseline_mib"), med("rss_after_import_mib"), med("rss_after_load_mib"), med("peak_mib"),
        med("rss_after_load_mib") - med("rss_baseline_mib"), med("peak_mib") - med("rss_baseline_mib")))
    print("load s (import + first call): %s   median %.3f" % ([round(r["load_seconds"], 3) for r in runs], med("load_seconds")))
    for k in ("latency_raw_ms", "latency_sys_ms"):
        print(k, {q: round(statistics.median(r[k][q] for r in runs), 3) for q in ("median", "p95", "max")})
    for mode in ("raw", "sys"):
        cm = defaultdict(Counter)
        for i, x in res.items():
            r = rows[i]
            if r["cat"] == "long": cm[r["expect"]][lab(x[mode])] += 1
        cols = C5 + ["other", "und"]
        print(f"-- {mode}: confusion on long text (8 per language), rows=true, cols=pred")
        print("      " + " ".join(f"{c:>5}" for c in cols))
        for t in C5: print(f"{t:>5} " + " ".join(f"{cm[t][c]:>5}" for c in cols))
        for l in C5:
            tp = cm[l][l]; pp = sum(cm[t][l] for t in C5); n = sum(cm[l].values())
            print(f"   {l}: precision {tp}/{pp}  recall {tp}/{n}", end=";")
        nonab = [(rows[i]["expect"], x[mode]) for i, x in res.items() if rows[i]["cat"] == "long" and x[mode] != "und"]
        print(f"\n   coverage {len(nonab)}/40, accuracy among non-abstained {sum(e == p for e, p in nonab)}/{len(nonab)}")
    by = defaultdict(list)
    for i, x in res.items(): by[rows[i]["cat"]].append((rows[i], x))
    sh = by["short"]
    print("-- short (<20 letters, 4 per lang): raw correct %d/20; raw labels %s; sys und %d/20" % (
        sum(r["expect"] == x["raw"] for r, x in sh), [x["raw"] for r, x in sh], sum(x["sys"] == "und" for r, x in sh)))
    for r, x in sh:
        if r["expect"] in ("hi","mr","ne"): pass
    print("-- ambiguous Devanagari (6): raw", [x["raw"] for r, x in by["ambiguous"]], "sys", [x["sys"] for r, x in by["ambiguous"]])
    print("-- mixed (8): expect / raw top / raw top3 / sys")
    for r, x in by["mixed"]: print("   ", r["expect"], "|", x["raw"], "|", x["raw_top"][:3], "|", x["sys"], x["sys_why"])
    for c in ("digits", "out_of_set", "corrupted"):
        print(f"-- {c} ({len(by[c])}): raw", [x["raw"] for r, x in by[c]], "sys", [x["sys"] for r, x in by[c]])
    report[a] = {"deterministic": det}
