"""M3 detector resource gate (M3-PLAN §6 PR 3.2, §9; owner decision P-8).

Measures the real ``app.language.detect`` path in the project's locked environment. Each
measurement runs in a fresh interpreter that first applies the job child's RLIMIT_AS (Linux),
as app/orchestration/child.py does. The parent never imports numpy or py3langid.

Run from backend/:  uv run python ../scripts/measure_detector.py [--check] [--out FILE]
--check exits non-zero if a wheel exceeds 150 MB, added peak RSS exceeds 300 MiB, or the
import fails under RLIMIT_AS. Memory limits are enforced on Linux only (macOS reports).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
import tomllib
from importlib.metadata import distribution
from pathlib import Path

MIB = 1024 * 1024
WHEEL_LIMIT_BYTES = 150 * 1000 * 1000  # 150 MB
ADDED_RSS_LIMIT_MIB = 300
LIMIT_AS = 2 * 1024 * MIB  # app/config.py child_memory_limit_bytes default
PACKAGES = ("py3langid", "numpy")
LINUX = sys.platform.startswith("linux")
BACKEND = Path(__file__).resolve().parents[1] / "backend"
SAMPLES = [
    "The invoice must be paid within thirty days of the delivery date.",
    "कृपया आवेदन पत्र के साथ अपना पहचान पत्र जमा करें।",
    "या महिन्याचे वीज बिल पुढच्या आठवड्यापर्यंत भरावे लागेल.",
    "यो महिनाको बिजुलीको बिल अर्को हप्तासम्म तिर्नुपर्नेछ।",
    "આ મહિનાનું વીજળી બિલ આવતા અઠવાડિયા સુધીમાં ભરવાનું રહેશે.",
    "Please submit the form आज बेलुकासम्म निवेदन पेश गर्नुहोस्।",
    "অনুগ্রহ করে আবেদনপত্রের সাথে পরিচয়পত্র জমা দিন।",
    "Total 500",
]


def _status() -> dict[str, int]:
    out: dict[str, int] = {}
    if LINUX:
        for line in Path("/proc/self/status").read_text().splitlines():
            k, _, v = line.partition(":")
            if k in ("VmRSS", "VmHWM", "VmPeak", "Threads"):
                out[k] = int(v.split()[0])
    else:
        import resource

        out["VmHWM"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024  # bytes on macOS
    return out


def _rss_kib(pid: int, field: str) -> int:
    for line in (
        Path(f"/proc/{pid}/{'status' if field == 'VmRSS' else 'smaps_rollup'}")
        .read_text()
        .splitlines()
    ):
        if line.startswith(field + ":"):
            return int(line.split()[1])
    return 0


def child(mode: str) -> None:
    if LINUX:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (LIMIT_AS, LIMIT_AS))
    import unicodedata

    base = _status()
    t0 = time.perf_counter()
    from app.language import detect

    detect.detect_block(SAMPLES[0])  # forces the lazy model load
    load_s = time.perf_counter() - t0
    loaded = _status()
    if mode == "pair":
        print(json.dumps({"ready": True}), flush=True)
        sys.stdin.readline()
        print(json.dumps({"base": base, "end": _status()}), flush=True)
        return
    lat: list[float] = []
    for _ in range(250):
        for s in SAMPLES:
            a = time.perf_counter()
            detect.detect_block(s)
            lat.append((time.perf_counter() - a) * 1000)
    blocks = [SAMPLES[i % len(SAMPLES)] for i in range(50 * 40)]  # 50 pages x 40 blocks
    t0 = time.perf_counter()
    detect.distribution(detect.detect_block(unicodedata.normalize("NFC", b)) for b in blocks)
    doc_s = time.perf_counter() - t0
    lat.sort()
    print(
        json.dumps(
            {
                "baseline": base,
                "loaded": loaded,
                "end": _status(),
                "load_s": round(load_s, 4),
                "block_ms": {
                    "n": len(lat),
                    "median": round(statistics.median(lat), 4),
                    "p99": round(lat[int(0.99 * len(lat))], 4),
                    "max": round(lat[-1], 4),
                },
                "doc_50_pages": {"blocks": len(blocks), "seconds": round(doc_s, 4)},
            }
        ),
        flush=True,
    )


def _spawn(mode: str) -> subprocess.Popen[str]:
    env = {**os.environ, "PYTHONPATH": str(BACKEND)}
    return subprocess.Popen(
        [sys.executable, __file__, "--child", mode],
        cwd=BACKEND,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def _wheels() -> dict[str, object]:
    lock = tomllib.loads((BACKEND / "uv.lock").read_text())
    out: dict[str, object] = {}
    for pkg in lock["package"]:
        if pkg["name"] in PACKAGES:
            wheels = pkg.get("wheels", [])
            os_tag = "manylinux" if LINUX else "macosx"
            here = [
                w
                for w in wheels
                if w["url"].endswith("-none-any.whl")
                or (
                    "cp312-cp312" in w["url"]
                    and platform.machine() in w["url"]
                    and os_tag in w["url"]
                )
            ]
            out[pkg["name"]] = {
                "version": pkg["version"],
                "this_platform_bytes": [w["size"] for w in here],
                "largest_any_platform_bytes": max(w["size"] for w in wheels),
            }
    return out


def _installed_bytes() -> dict[str, int]:
    res = {}
    for name in PACKAGES:
        dist = distribution(name)
        res[name] = sum(f.size or 0 for f in dist.files or [] if f.hash)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--child")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.child:
        child(args.child)
        return 0
    singles = []
    for _ in range(3):
        p = _spawn("single")
        out, _ = p.communicate()
        if p.returncode != 0:
            print("FAIL: detector import or run failed under RLIMIT_AS", file=sys.stderr)
            return 1
        r = json.loads(out)
        r["added_peak_mib"] = round(
            (r["end"]["VmHWM"] - r["baseline"].get("VmRSS", r["baseline"]["VmHWM"])) / 1024, 1
        )
        singles.append(r)
    pair: dict[str, object] = {}
    if LINUX:
        ps = [_spawn("pair") for _ in range(2)]
        for p in ps:
            assert p.stdout is not None
            json.loads(p.stdout.readline())
        pair = {
            "rss_mib": [round(_rss_kib(p.pid, "VmRSS") / 1024, 1) for p in ps],
            "pss_mib": [round(_rss_kib(p.pid, "Pss") / 1024, 1) for p in ps],
        }
        for p in ps:
            assert p.stdin is not None
            p.stdin.write("\n")
            p.stdin.flush()
            p.wait()
        pair["sum_pss_mib"] = round(sum(pair["pss_mib"]), 1)  # type: ignore[arg-type]
    result = {
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "wheels": _wheels(),
        "installed_bytes": _installed_bytes(),
        "installed_mib_total": round(sum(_installed_bytes().values()) / MIB, 1),
        "rlimit_as_bytes": LIMIT_AS if LINUX else None,
        "single_process_runs": singles,
        "two_concurrent_processes": pair,
    }
    text = json.dumps(result, indent=1)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")
    failures = []
    for name, w in result["wheels"].items():  # type: ignore[attr-defined]
        if w["largest_any_platform_bytes"] > WHEEL_LIMIT_BYTES:
            failures.append(f"{name} wheel {w['largest_any_platform_bytes']} bytes > 150 MB")
    if LINUX and max(s["added_peak_mib"] for s in singles) > ADDED_RSS_LIMIT_MIB:
        failures.append("added peak RSS > 300 MiB")
    for f in failures:
        print("FAIL:", f, file=sys.stderr)
    return 1 if args.check and failures else 0


if __name__ == "__main__":
    sys.exit(main())
