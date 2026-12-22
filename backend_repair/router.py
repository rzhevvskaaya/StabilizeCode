"""Router agent: which repair action to try next, given the failure state and the remaining money.

For a list of independent-cost options where trying stops at the first success, expected cost until success is minimal
when options are tried in decreasing order of ``p / c`` (success probability per dollar). The router estimates ``p`` and
``c`` per failure state from earlier runs. Rare states are shrunk towards the overall success rate of the action:

    p(a | s) = (successes(a, s) + m * p(a)) / (n(a, s) + m),   p(a) = (successes(a) + 1) / (n(a) + 2)

All actions restart from the same failed file, so recorded paired outcomes can be replayed exactly: a policy that tries
``a`` and then ``b`` costs what ``a`` and ``b`` really cost. No extra API calls and no independence assumption are needed
to *evaluate* a policy (independence is only assumed when *choosing* the order).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

ROUTABLE = ("self_repair", "cheap_review", "strong_review", "strong_patch", "strong_rewrite")
DEFAULT_ORDER = ["self_repair", "strong_review", "strong_patch", "strong_rewrite"]


@dataclass
class Estimate:
    action: str
    p: float
    usd: float
    n: int

    @property
    def index(self) -> float:
        return self.p / self.usd if self.usd > 0 else float("inf")


@dataclass
class Router:
    """``table[state]`` = actions ordered by p/c. Unknown states fall back to the pooled order."""

    table: dict[str, list[Estimate]] = field(default_factory=dict)
    pooled: list[Estimate] = field(default_factory=list)

    @classmethod
    def fit(cls, rows: Iterable[dict], actions: Iterable[str] = ROUTABLE, strength: float = 5.0) -> "Router":
        """``rows`` need: action, state, green, usd."""
        actions, rows = list(actions), list(rows)
        by_action, by_state = defaultdict(list), defaultdict(list)
        for r in rows:
            by_action[r["action"]].append(r)
            by_state[r["state"], r["action"]].append(r)
        prior = {a: (sum(r["green"] for r in by_action[a]) + 1) / (len(by_action[a]) + 2) for a in actions if by_action[a]}
        mean_usd = {a: sum(r["usd"] for r in by_action[a]) / len(by_action[a]) for a in prior}
        pooled = [Estimate(a, prior[a], mean_usd[a], len(by_action[a])) for a in prior]
        table = {}
        for state in {r["state"] for r in rows}:
            estimates = []
            for a in prior:
                seen = by_state[state, a]
                p = (sum(r["green"] for r in seen) + strength * prior[a]) / (len(seen) + strength)
                usd = sum(r["usd"] for r in seen) / len(seen) if seen else mean_usd[a]
                estimates.append(Estimate(a, p, usd, len(seen)))
            table[state] = sorted(estimates, key=lambda e: -e.index)
        return cls(table, sorted(pooled, key=lambda e: -e.index))

    def plan(self, state: str) -> list[Estimate]:
        return self.table.get(state) or self.pooled or [Estimate(a, 0.5, 0.0, 0) for a in DEFAULT_ORDER]

    def choose(self, state: str, tried: set[str], remaining_usd: float) -> Estimate | None:
        """Best untried action whose expected cost still fits; ``None`` = stop."""
        return next((e for e in self.plan(state) if e.action not in tried and e.usd <= remaining_usd), None)

    def save(self, path: Path) -> None:
        dump = {s: [vars(e) for e in plan] for s, plan in {**self.table, "*": self.pooled}.items()}
        path.write_text(json.dumps(dump, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Router":
        raw = {s: [Estimate(**e) for e in plan] for s, plan in json.loads(path.read_text(encoding="utf-8")).items()}
        return cls(pooled=raw.pop("*", []), table=raw)
