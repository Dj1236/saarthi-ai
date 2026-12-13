"""Wilson score interval (95%) for a proportion k/n (M7: every reported proportion).

    python scripts/eval/wilson.py 42 50   ->  0.84 [0.715, 0.917]
"""

from __future__ import annotations

import math
import sys

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n <= 0 or not 0 <= k <= n:
        raise ValueError("need 0 <= k <= n and n > 0")
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def fmt(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {k / n:.3f} [{lo:.3f}, {hi:.3f}]"


# Self-check against published values (Newcombe 1998, Table I: 81/263 -> 0.2553-0.3662).
_lo, _hi = wilson(81, 263)
assert abs(_lo - 0.2553) < 5e-4 and abs(_hi - 0.3662) < 5e-4, (_lo, _hi)
assert wilson(0, 10)[0] < 1e-12 and wilson(10, 10)[1] > 1 - 1e-12

if __name__ == "__main__":
    print(fmt(int(sys.argv[1]), int(sys.argv[2])))
