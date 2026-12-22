"""Compare runs that repaired the SAME failed backends with different strong models (e.g. Qwen and GPT).

Each run is analysed with its own prices. Across runs the comparison is paired: failure by failure, the same file was
repaired, so the difference between the strong models is measured without sampling new failures.
"""

from __future__ import annotations

import math
import statistics
from pathlib import Path

from backend_repair.actions import LABELS, MAIN_ACTIONS, PROPOSED
from backend_repair.analysis import Analysis, _ctg, _interval, _pct, _rate, _table, _usd
from backend_repair.experiment import read_manifest
from backend_repair.settings import Settings
from backend_repair.stats import cluster_bootstrap, mcnemar_exact

STRONG_ACTIONS = ("strong_review", "strong_patch", "strong_rewrite")


def _load(run: Path) -> Analysis:
    manifest = read_manifest(run)
    if manifest is None or "config" not in manifest:
        raise SystemExit(f"{run} has no manifest.json with a config: run `repair` and `analyze` there first")
    return Analysis(run, Settings.from_dict(manifest["config"]))


def _ratio(rows_a: list[dict], rows_b: list[dict]) -> tuple[float, float, float]:
    """Cost per solved of a / of b with a paired bootstrap over scenarios."""
    joint = [{"scenario": a["scenario"], "a": a, "b": b} for a, b in zip(rows_a, rows_b, strict=True)]

    def stat(rows):
        x, y = _ctg([r["a"] for r in rows]), _ctg([r["b"] for r in rows])
        return math.nan if math.isinf(x) and math.isinf(y) else (math.inf if math.isinf(x) else x / y)

    return stat(joint), *cluster_bootstrap(joint, stat)


def _diff(rows_a: list[dict], rows_b: list[dict]) -> tuple[float, float, float]:
    """Solved share of a minus b, paired, with a bootstrap over scenarios."""
    joint = [{"scenario": a["scenario"], "d": a["green"] - b["green"]} for a, b in zip(rows_a, rows_b, strict=True)]
    return statistics.mean(r["d"] for r in joint), *cluster_bootstrap(joint, lambda rs: statistics.mean(r["d"] for r in rs))


def _pp(x: float) -> str:
    return f"{100 * x:+.0f} pp"


def _r(x: float) -> str:
    return "n/a" if math.isnan(x) else ("inf" if math.isinf(x) else f"{x:.2f}")


def compare(runs: list[Path], report: Path) -> Path:
    analyses = [_load(r) for r in runs]
    names = [a.settings.strong.model for a in analyses]
    common = sorted(set.intersection(*(set(a.pairs) for a in analyses)))
    if not common:
        raise SystemExit("The runs share no failed backend. Create the second run with `repair --from <first run>`.")
    cheap = {a.settings.cheap.model for a in analyses}
    if len(cheap) > 1:
        raise SystemExit(f"The runs use different cheap models {sorted(cheap)}: they are not comparable.")

    def rows(a: Analysis, action: str) -> list[dict]:
        return [a.pairs[f][action] for f in common]

    # 1. every action in every run
    head = ["Action"] + [f"{n}: solved / $ per 1000 solved" for n in names]
    table1 = [[LABELS[act]] + [f"{_pct(_rate(rows(a, act)))} / {_usd(_ctg(rows(a, act)))}" for a in analyses]
              for act in MAIN_ACTIONS]

    # 2. the questions of the project, per run
    table2 = []
    for name, a in zip(names, analyses):
        s = a.settings
        rw = _ratio(rows(a, PROPOSED), rows(a, "strong_rewrite"))
        cr = _diff(rows(a, PROPOSED), rows(a, "cheap_review"))
        st = _diff(rows(a, "strong_rewrite"), rows(a, "self_repair"))
        cost = statistics.mean(r["usd"] for r in rows(a, PROPOSED)) / statistics.mean(r["usd"] for r in rows(a, "strong_rewrite"))
        table2.append([name, f"{s.strong.price.output / s.cheap.price.output:.1f}x", f"{cost:.2f}",
                       f"{_r(rw[0])} {_interval(rw[1], rw[2], _r)}", f"{_pp(st[0])} {_interval(st[1], st[2], _pp)}",
                       f"{_pp(cr[0])} {_interval(cr[1], cr[2], _pp)}"])
    head2 = ["Strong model", "Output price vs cheap", "Review / rewrite, cost per attempt",
             "Review / rewrite, cost per solved (95% CI)", "Is it stronger? Rewrite minus self-repair, solved",
             "Does a strong reviewer help? Strong minus cheap review, solved"]

    # 3. the strong models against each other, failure by failure
    table3 = []
    base, base_name = analyses[0], names[0]
    for a, name in zip(analyses[1:], names[1:]):
        for act in STRONG_ACTIONS:
            x, y = rows(a, act), rows(base, act)
            d = _diff(x, y)
            p = mcnemar_exact([r["green"] for r in x], [r["green"] for r in y])
            ratio = _ratio(x, y)
            table3.append([f"{LABELS[act]}: {name} vs {base_name}", f"{_pp(d[0])} {_interval(d[1], d[2], _pp)}", f"{p:.3f}",
                           f"{_r(ratio[0])} {_interval(ratio[1], ratio[2], _r)}"])
    head3 = ["Comparison", "Difference in solved share (95% CI)", "McNemar p", "Cost-per-solved ratio (95% CI)"]

    mock = any(a.manifest.get("mock") for a in analyses)
    text = f"""# Comparison of strong models on the same failures

{"> **MOCK RUN. Invented numbers.**" + chr(10) + chr(10) if mock else ""}Runs: {", ".join(f"`{r}` ({n})" for r, n in zip(runs, names))}.
Cheap model in all runs: `{cheap.pop()}`. Failures compared: **{len(common)}** from {len({f.split('#')[0] for f in common})} scenarios,
the same backends in every run. Each run is priced with its own list prices. Intervals: bootstrap over scenarios.

## 1. All actions

{_table(head, table1)}

## 2. The project's questions for each strong model

{_table(head2, table2)}

Below 1 in the cost columns means review is cheaper. "Is it stronger?" above 0 means the strong model repairs better than the
cheap one; only then can a strong reviewer be expected to beat a cheap reviewer.

## 3. Strong models against each other, failure by failure

{_table(head3, table3) if table3 else "Only one run given."}

Ratios below 1 mean the first named model is cheaper per solved failure. Exploratory: not corrected for multiple comparisons.
"""
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(text, encoding="utf-8")
    return report
