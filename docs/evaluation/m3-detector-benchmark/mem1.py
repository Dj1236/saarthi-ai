import json, resource, sys, time, psutil
P = psutil.Process(); r = lambda: P.memory_info().rss / 2**20
rows = json.load(open("benchset.json"))["rows"]
base = r(); t = time.perf_counter()
from py3langid.langid import LanguageIdentifier, MODEL_FILE
ident = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
mode = sys.argv[1]
if mode != "full": ident.set_languages(["en", "hi", "gu", "mr", "ne"] if mode == "all5" else ["hi", "mr", "ne"])
ident.classify("warm up"); load = time.perf_counter() - t; loaded = r()
for _ in range(20):
    for x in rows: ident.classify(x["text"])
pk = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20
print(f"{mode}: baseline {base:.1f} loaded {loaded:.1f} (+{loaded-base:.1f}) peak {pk:.1f} (+{pk-base:.1f}) load {load:.3f}s")
