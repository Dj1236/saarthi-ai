"""Linux resource measurement for the rule-C prototype (py3langid 0.4.0, one model instance).
Each measurement runs in a fresh interpreter that first applies the job child's 2 GiB RLIMIT_AS,
as backend/app/orchestration/child.py does. The parent never imports numpy or py3langid.
Usage (Linux only): python -I linux_bench.py BENCH_DIR OUT_JSON
Run through linux_bench.sh, which also measures wheel and installed sizes."""
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from importlib.metadata import version

LIMIT_AS = 2 * 1024 * 1024 * 1024  # backend/app/config.py child_memory_limit_bytes default
MIB = 1024 * 1024


def status():
    out = {}
    for line in open("/proc/self/status"):
        k, _, v = line.partition(":")
        if k in ("VmRSS", "VmHWM", "VmPeak", "VmSize", "Threads"):
            out[k] = int(v.split()[0])
    return out


def pss_kib(pid):
    for line in open(f"/proc/{pid}/smaps_rollup"):
        if line.startswith("Pss:"):
            return int(line.split()[1])
    return None


def child(bench, mode):
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (LIMIT_AS, LIMIT_AS))
    import unicodedata  # noqa: F401  (stdlib the rule uses, imported before the baseline)
    base = status()
    sys.path.insert(0, bench)
    t0 = time.perf_counter()
    import rule3
    load_s = time.perf_counter() - t0
    loaded = status()
    rows = []
    for name in ("benchset.json", "supplement.json"):
        rows += json.load(open(os.path.join(bench, name), encoding="utf-8"))["rows"]
    for _ in range(3):
        for r in rows:
            rule3.block(r["text"])
    if mode == "pair":
        print(json.dumps({"ready": True}), flush=True)
        sys.stdin.readline()
        print(json.dumps({"base": base, "loaded": loaded, "end": status()}), flush=True)
        return
    long_rows = [r["text"] for r in rows if r["cat"] == "long"]
    rank_ms, block_ms = [], []
    for _ in range(50):
        for t in long_rows:
            a = time.perf_counter(); rule3.FULL.rank(t); b = time.perf_counter()
            rule3.block(t); c = time.perf_counter()
            rank_ms.append((b - a) * 1000); block_ms.append((c - b) * 1000)
    # 50-page synthetic document: 40 blocks per page drawn in order from both sets
    blocks = [rows[i % len(rows)]["text"] for i in range(50 * 40)]
    t0 = time.perf_counter()
    for t in blocks:
        rule3.block(unicodedata.normalize("NFC", t))
    doc_s = time.perf_counter() - t0
    q = lambda xs, p: sorted(xs)[min(len(xs) - 1, int(p * len(xs)))]
    print(json.dumps({
        "baseline": base, "loaded": loaded, "end": status(), "load_s": round(load_s, 4),
        "rank_ms": {"n": len(rank_ms), "median": round(statistics.median(rank_ms), 4), "p99": round(q(rank_ms, 0.99), 4), "max": round(max(rank_ms), 4)},
        "block_ms": {"n": len(block_ms), "median": round(statistics.median(block_ms), 4), "p99": round(q(block_ms, 0.99), 4), "max": round(max(block_ms), 4)},
        "doc_50_pages": {"blocks": len(blocks), "chars": sum(map(len, blocks)), "seconds": round(doc_s, 4)},
    }), flush=True)


def run_single(bench):
    p = subprocess.run([sys.executable, "-I", __file__, "--child", bench, "single"], capture_output=True, text=True, check=True)
    return json.loads(p.stdout)


def run_pair(bench):
    ps = [subprocess.Popen([sys.executable, "-I", __file__, "--child", bench, "pair"], stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, text=True) for _ in range(2)]
    for p in ps:
        assert json.loads(p.stdout.readline())["ready"]
    # Both children are loaded and have run the set: sample them together.
    rss = [int(next(l for l in open(f"/proc/{p.pid}/status") if l.startswith("VmRSS")).split()[1]) for p in ps]
    pss = [pss_kib(p.pid) for p in ps]
    ends = []
    for p in ps:
        p.stdin.write("\n"); p.stdin.flush()
        ends.append(json.loads(p.stdout.readline())); p.wait()
    return {"rss_kib": rss, "pss_kib": pss, "sum_rss_mib": round(sum(rss) / 1024, 1),
            "sum_pss_mib": round(sum(pss) / 1024, 1),
            "added_hwm_mib_each": [round((e["end"]["VmHWM"] - e["base"]["VmRSS"]) / 1024, 1) for e in ends]}


def main():
    if sys.argv[1] == "--child":
        return child(sys.argv[2], sys.argv[3])
    bench, out = sys.argv[1], sys.argv[2]
    singles = [run_single(bench) for _ in range(3)]
    for s in singles:
        s["added_loaded_mib"] = round((s["loaded"]["VmRSS"] - s["baseline"]["VmRSS"]) / 1024, 1)
        s["added_peak_mib"] = round((s["end"]["VmHWM"] - s["baseline"]["VmRSS"]) / 1024, 1)
    result = {
        "synthetic": True,
        "platform": {"machine": platform.machine(), "system": platform.system(), "release": platform.release(),
                     "python": platform.python_version(), "cpu_count": os.cpu_count(), "libc": platform.libc_ver()},
        "versions": {"py3langid": version("py3langid"), "numpy": version("numpy")},
        "rlimit_as_bytes": LIMIT_AS,
        "single_process_runs": singles,
        "two_concurrent_processes": run_pair(bench),
    }
    json.dump(result, open(out, "w"), indent=1)
    print(json.dumps({k: result[k] for k in ("platform", "versions")}))
    for s in singles:
        print(f"load {s['load_s']} s; added loaded {s['added_loaded_mib']} MiB; added peak {s['added_peak_mib']} MiB; "
              f"VmPeak {s['end']['VmPeak'] // 1024} MiB; threads {s['end']['Threads']}; block median {s['block_ms']['median']} ms; "
              f"50 pages {s['doc_50_pages']['seconds']} s")
    print("pair:", result["two_concurrent_processes"])


if __name__ == "__main__":
    main()
