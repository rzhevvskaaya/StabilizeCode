"""Statistics for paired, clustered data. Failures of one scenario are not independent, so scenarios are resampled."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Callable, Sequence

import numpy as np


def cluster_bootstrap(rows: Sequence[dict], statistic: Callable[[list[dict]], float], n: int = 4000,
                      seed: int = 0) -> tuple[float, float]:
    """95% percentile interval; ``rows`` carry a ``scenario`` key. NaN/inf draws are kept as inf (undefined cost)."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[r["scenario"]].append(r)
    if len(groups) < 2:
        return math.nan, math.nan
    keys, rng, values = list(groups), np.random.default_rng(seed), []
    for _ in range(n):
        picked = [r for k in rng.integers(len(keys), size=len(keys)) for r in groups[keys[k]]]
        values.append(statistic(picked))
    values.sort(key=lambda v: math.inf if math.isnan(v) else v)
    return values[int(0.025 * (n - 1))], values[int(0.975 * (n - 1))]


def mcnemar_exact(a: Sequence[bool], b: Sequence[bool]) -> float:
    """Two-sided exact McNemar test for paired binary outcomes."""
    only_a = sum(x and not y for x, y in zip(a, b, strict=True))
    only_b = sum(y and not x for x, y in zip(a, b, strict=True))
    n = only_a + only_b
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(only_a, only_b) + 1)) / 2**n
    return min(1.0, 2 * tail)


def holm(p_values: dict[str, float]) -> dict[str, float]:
    """Holm-adjusted p-values."""
    adjusted, running, m = {}, 0.0, len(p_values)
    for i, (name, p) in enumerate(sorted(p_values.items(), key=lambda kv: kv[1])):
        running = max(running, min(1.0, (m - i) * p))
        adjusted[name] = running
    return adjusted


def cost_to_green(usd: Sequence[float], green: Sequence[bool]) -> float:
    """Total spending divided by the number of solved failures."""
    solved = sum(green)
    return sum(usd) / solved if solved else math.inf
