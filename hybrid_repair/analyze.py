"""Stage 3 - metrics, paired statistics, category breakdown, price sensitivity, GO / PIVOT / STOP.

Reads results.jsonl (+ failures.jsonl) and writes analysis.md, summary.json and pareto.png.

Definitions (match the review, section 5):
  pass@1         share of failed solutions that end up fully correct (dev + hidden holdout tests)
  Cost-to-Green  total USD spent by a method on ALL failures (reviewer + repair + every failed
                 resample [+ the initial failed generation, default]) / number of solved failures
  Anchor Break   share of repairs whose AST (alpha-normalised) distance to the failed code >= tau
                 (secondary: share whose dev-test behaviour changed) - see anchor.py
Resampling unit for every CI/test: the failure (task_id, sample), paired across methods.
Costs are RE-COMPUTED from raw token counts, so any tariff / price ratio can be applied here.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
PRIMARY = ["B1", "B2", "B2eq", "B3", "M1"]


# ------------------------------------------------------------------------------------ loading
def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class Tariff:
    """USD per 1M tokens for both roles; may rescale the strong model to a target price ratio."""

    def __init__(self, base: dict, overrides: dict, ratio: float | None):
        self.p = {r: dict(base[r]) for r in ("weak", "strong")}
        for k, v in overrides.items():
            role, kind = k.split("_")
            if v is not None:
                self.p[role][kind + "_per_m"] = v
        if ratio:
            for kind in ("input_per_m", "output_per_m"):
                self.p["strong"][kind] = self.p["weak"][kind] * ratio

    def usd(self, role: str, tin: int, tout: int) -> float:
        q = self.p[role]
        return (tin * q["input_per_m"] + tout * q["output_per_m"]) / 1e6


def build_units(rows: list[dict], tariff: Tariff, include_initial: bool) -> tuple[list, dict]:
    """-> (unit ids, {method: {'solved': arr, 'cost': arr, 'abr': arr, ...}}) aligned across methods."""
    by = defaultdict(lambda: defaultdict(list))  # method -> unit -> [row,...] (one per seed)
    for r in rows:
        by[r["method"]][(r["task_id"], r["sample"])].append(r)
    common = None
    for m, d in by.items():
        common = set(d) if common is None else common & set(d)
    units = sorted(common or [])
    out: dict[str, dict] = {}
    for m, d in by.items():
        cols = defaultdict(list)
        for u in units:
            rs = d[u]
            cols["solved"].append(np.mean([r["solved"] for r in rs]))
            c = []
            for r in rs:
                usd = sum(tariff.usd(x["role"], x["in"], x["out"]) for x in r["usage"])
                if include_initial:
                    usd += tariff.usd("weak", r["initial"]["in"], r["initial"]["out"])
                c.append(usd)
            cols["cost"].append(np.mean(c))
            cols["abr"].append(np.mean([bool(r.get("anchor_break")) for r in rs]))
            cols["beh"].append(np.mean([bool(r.get("behavior_changed")) for r in rs]))
            cols["calls"].append(np.mean([len(r["usage"]) for r in rs]))
        out[m] = {k: np.array(v, dtype=float) for k, v in cols.items()}
        first = {u: d[u][0] for u in units}
        out[m]["band"] = [first[u]["pass_band"] for u in units]
        out[m]["ftype"] = [first[u]["failure_type"] for u in units]
        out[m]["rows"] = [d[u] for u in units]
    return units, out


# ------------------------------------------------------------------------------------ statistics
def ctg(cost: np.ndarray, solved: np.ndarray) -> float:
    s = solved.sum()
    return float(cost.sum() / s) if s > 0 else math.inf


def boot_idx(n: int, B: int, rng: np.random.Generator) -> np.ndarray:
    return rng.integers(0, n, size=(B, n))


def ci(x: np.ndarray, lo=2.5, hi=97.5):
    x = x[np.isfinite(x)]
    return (float(np.percentile(x, lo)), float(np.percentile(x, hi))) if len(x) else (math.nan, math.nan)


def mcnemar_exact(a: np.ndarray, b: np.ndarray) -> float:
    """Two-sided exact McNemar p for paired binary outcomes (a, b rounded to 0/1)."""
    a, b = a > 0.5, b > 0.5
    n01, n10 = int((~a & b).sum()), int((a & ~b).sum())
    n = n01 + n10
    if n == 0:
        return 1.0
    k = min(n01, n10)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * p)


def fmt_ci(v, c, pct=False, money=False):
    if pct:
        return f"{v:.1%} [{c[0]:.1%}, {c[1]:.1%}]"
    if money:
        return f"${v:.5f} [${c[0]:.5f}, ${c[1]:.5f}]" if math.isfinite(v) else "inf"
    return f"{v:.3f} [{c[0]:.3f}, {c[1]:.3f}]"


# ------------------------------------------------------------------------------------ report parts
def summary_table(U, methods, idx_boot):
    lines = ["| Method | n | pass@1 [95% CI] | Cost-to-Green $/solved [95% CI] | mean $/failure | Anchor Break (AST) | Behaviour changed | mean calls |",
             "|---|---|---|---|---|---|---|---|"]
    summ = {}
    for m in methods:
        d = U[m]
        n = len(d["solved"])
        p = d["solved"].mean()
        pc = ci(d["solved"][idx_boot].mean(axis=1))
        cg = ctg(d["cost"], d["solved"])
        cgs = np.array([ctg(d["cost"][i], d["solved"][i]) for i in idx_boot])
        cc = ci(cgs)
        abr, beh = d["abr"].mean(), d["beh"].mean()
        lines.append(f"| {m} | {n} | {fmt_ci(p, pc, pct=True)} | {fmt_ci(cg, cc, money=True)} | "
                     f"${d['cost'].mean():.5f} | {abr:.1%} | {beh:.1%} | {d['calls'].mean():.1f} |")
        summ[m] = {"n": n, "pass_at_1": p, "pass_ci": pc, "cost_to_green": cg, "ctg_ci": cc,
                   "mean_cost": float(d["cost"].mean()), "anchor_break_rate": abr, "behavior_changed_rate": beh}
    return "\n".join(lines), summ


def paired_table(U, methods, ref, idx_boot):
    if ref not in U:
        return ""
    lines = [f"Paired differences vs **{ref}** (bootstrap over failures; positive = {ref} better):", "",
             f"| Baseline | Δpass@1 ({ref} − X) [95% CI] | McNemar p | Cost-to-Green reduction of {ref} vs X [95% CI] |",
             "|---|---|---|---|"]
    r = U[ref]
    for m in methods:
        if m == ref:
            continue
        d = U[m]
        dp = r["solved"].mean() - d["solved"].mean()
        dps = r["solved"][idx_boot].mean(axis=1) - d["solved"][idx_boot].mean(axis=1)
        red = 1 - ctg(r["cost"], r["solved"]) / ctg(d["cost"], d["solved"])
        reds = np.array([1 - ctg(r["cost"][i], r["solved"][i]) / ctg(d["cost"][i], d["solved"][i]) for i in idx_boot])
        lines.append(f"| {m} | {dp:+.1%} [{ci(dps)[0]:+.1%}, {ci(dps)[1]:+.1%}] | {mcnemar_exact(r['solved'], d['solved']):.3f} | "
                     f"{red:+.1%} [{ci(reds)[0]:+.1%}, {ci(reds)[1]:+.1%}] |")
    return "\n".join(lines)


def category_tables(U, methods, key):
    cats = sorted(set(U[methods[0]][key]))
    lines = [f"| {key} | n | " + " | ".join(f"{m} pass@1 / $CtG" for m in methods) + " |",
             "|---|---|" + "---|" * len(methods)]
    for c in cats:
        mask = np.array([x == c for x in U[methods[0]][key]])
        cells = []
        for m in methods:
            d = U[m]
            s, co = d["solved"][mask], d["cost"][mask]
            g = ctg(co, s)
            cells.append(f"{s.mean():.0%} / " + (f"${g:.4f}" if math.isfinite(g) else "inf"))
        lines.append(f"| {c} | {int(mask.sum())} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def hypothesis_checks(U, summ, idx_boot) -> str:
    out = []
    if not all(m in U for m in ("M1", "B1", "B2", "B3")):
        return "(needs B1, B2, B3, M1)"
    # H1 - threshold payoff: logic bugs with >=50% public tests green
    band = np.array([b == ">=50%" for b in U["M1"]["band"]])
    if band.sum() >= 3:
        m1, b3 = U["M1"], U["B3"]
        out.append(f"**H1** (band >=50% dev-pass, n={int(band.sum())}): M1 pass@1 {m1['solved'][band].mean():.0%} vs B3 "
                   f"{b3['solved'][band].mean():.0%}; Cost-to-Green M1 ${ctg(m1['cost'][band], m1['solved'][band]):.4f} vs B3 "
                   f"${ctg(b3['cost'][band], b3['solved'][band]):.4f}.")
    else:
        out.append("**H1**: fewer than 3 failures in the >=50% band - not testable with this sample.")
    # H2 - anchoring
    m1, b1 = U["M1"], U["B1"]
    dd = m1["solved"].mean() - b1["solved"].mean()
    out.append(f"**H2** (M1 vs cheap self-repair): Δpass@1 = {dd:+.1%}; Anchor Break M1 {m1['abr'].mean():.1%} vs "
               f"B1 {b1['abr'].mean():.1%}; behaviour changed M1 {m1['beh'].mean():.1%} vs B1 {b1['beh'].mean():.1%}.")
    # H3 - gross failures
    g = np.array([b == "0%" for b in U["M1"]["band"]])
    if g.sum() >= 3:
        b2 = U["B2eq"] if "B2eq" in U else U["B2"]
        nm = "B2eq" if "B2eq" in U else "B2"
        out.append(f"**H3** (band 0% dev-pass, n={int(g.sum())}): M1 pass@1 {m1['solved'][g].mean():.0%} / "
                   f"${ctg(m1['cost'][g], m1['solved'][g]):.4f}  vs {nm} {b2['solved'][g].mean():.0%} / "
                   f"${ctg(b2['cost'][g], b2['solved'][g]):.4f} (H3 predicts blind sampling is not worse).")
    else:
        out.append("**H3**: fewer than 3 failures in the 0% band - not testable with this sample.")
    return "\n\n".join(out)


def decide(U, go_red: float, margin: float) -> tuple[str, str]:
    """Pilot passport (section 5): GO / PIVOT / STOP (+ INCONCLUSIVE when neither is met)."""
    m1, b1, b2, b3 = U["M1"], U["B1"], U["B2"], U["B3"]
    p1, pb1, pb2, pb3 = (x["solved"].mean() for x in (m1, b1, b2, b3))
    red = 1 - ctg(m1["cost"], m1["solved"]) / ctg(b3["cost"], b3["solved"])
    facts = (f"pass@1: M1 {p1:.1%}, B1 {pb1:.1%}, B2(k fixed) {pb2:.1%}, B3 {pb3:.1%}; "
             f"Cost-to-Green reduction M1 vs B3 = {red:+.1%} (GO needs >= {go_red:.0%}, "
             f"pass@1 M1 >= B3 - {margin:.0%})")
    if p1 <= pb1:
        return "STOP", "no pass@1 gain over cheap self-repair B1. " + facts
    if red >= go_red and p1 >= pb3 - margin:
        return "GO", facts
    if p1 < pb2:
        return "PIVOT", "M1 beats B1 but loses to blind resampling B2 -> move to an adaptive trigger. " + facts
    return "INCONCLUSIVE", "M1 beats B1, but the GO cost criterion is not met and M1 does not lose to B2. " + facts


def pareto_plot(U, methods, path: Path, idx_boot):
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fig, ax = plt.subplots(figsize=(6.4, 4.4))
    for m in methods:
        d = U[m]
        x = d["cost"].mean()
        y = d["solved"].mean()
        xs = d["cost"][idx_boot].mean(axis=1)
        ys = d["solved"][idx_boot].mean(axis=1)
        ax.errorbar(x, y, xerr=[[x - np.percentile(xs, 2.5)], [np.percentile(xs, 97.5) - x]],
                    yerr=[[y - np.percentile(ys, 2.5)], [np.percentile(ys, 97.5) - y]], fmt="o", capsize=3)
        ax.annotate(m, (x, y), textcoords="offset points", xytext=(6, 5), fontsize=9)
    ax.set_xlabel("mean total cost per failed task, USD")
    ax.set_ylabel("pass@1 after repair (holdout)")
    ax.set_title("Accuracy vs cost (95% bootstrap CI)")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    return True


# ------------------------------------------------------------------------------------ main
def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "output" / "hybrid"))
    ap.add_argument("--boot", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--repair-only-cost", action="store_true",
                    help="exclude the (shared) initial failed generation from Cost-to-Green")
    ap.add_argument("--price-ratios", default="5,10,20,50", help="strong/weak price ratios for sensitivity table")
    for k in ("weak_input", "weak_output", "strong_input", "strong_output"):
        ap.add_argument(f"--{k.replace('_', '-')}-price", type=float, default=None, help="USD / 1M tokens override")
    ap.add_argument("--go-cost-reduction", type=float, default=0.25)
    ap.add_argument("--noninferiority-margin", type=float, default=0.0,
                    help="GO requires pass@1(M1) >= pass@1(B3) - margin (0 = literally 'preserved')")
    a = ap.parse_args(argv)

    out_dir = Path(a.out)
    rows = load_jsonl(out_dir / "results.jsonl")
    if not rows:
        sys.exit("results.jsonl is empty")
    base = rows[0]["prices"]
    ov = {"weak_input": a.weak_input_price, "weak_output": a.weak_output_price,
          "strong_input": a.strong_input_price, "strong_output": a.strong_output_price}
    tariff = Tariff(base, ov, None)

    include_initial = not a.repair_only_cost
    units, U = build_units(rows, tariff, include_initial)
    methods = [m for m in PRIMARY if m in U] + sorted(m for m in U if m not in PRIMARY)
    rng = np.random.default_rng(a.seed)
    idx = boot_idx(len(units), a.boot, rng)

    tbl, summ = summary_table(U, methods, idx)
    md = [f"# Hybrid repair pilot - analysis\n",
          f"Failures analysed: **{len(units)}** (paired across methods) · seeds per failure: "
          f"{len(U[methods[0]]['rows'][0])} · models: weak `{rows[0]['models']['weak']}`, strong `{rows[0]['models']['strong']}`",
          f"Tariff (USD/1M tokens): weak {tariff.p['weak']}, strong {tariff.p['strong']} → ratio "
          f"{tariff.p['strong']['output_per_m'] / tariff.p['weak']['output_per_m']:.1f}x (output).",
          f"Cost-to-Green {'includes' if include_initial else 'EXCLUDES'} the initial failed weak generation.\n",
          "## 1. Main table\n", tbl]

    if "M1" in U:
        md += ["\n## 2. Paired comparisons\n", paired_table(U, [m for m in methods if m in PRIMARY], "M1", idx)]
    if all(m in U for m in ("M1", "B1", "B2", "B3")):
        verdict, why = decide(U, a.go_cost_reduction, a.noninferiority_margin)
        md += ["\n## 3. Pilot decision (passport rule)\n", f"### {verdict}\n", why,
               "\n> With ~50 failures the pass@1 CIs are wide: read the paired intervals above before acting on the label."]
    else:
        verdict = None
    if "M1" in U:
        md += ["\n## 4. Hypotheses H1-H3\n", hypothesis_checks(U, summ, idx)]
        md += ["\n## 5. By public-test pass band (dev tests)\n", category_tables(U, [m for m in methods if m in PRIMARY], "band"),
               "\n## 6. By dominant failure type\n", category_tables(U, [m for m in methods if m in PRIMARY], "ftype")]

    # hint ablation
    m1s = [m for m in methods if m.startswith("M1")]
    if len(m1s) > 1:
        lines = ["| Variant | cap | type | pass@1 | CtG | Anchor Break | hint truncated | hint contains code |",
                 "|---|---|---|---|---|---|---|---|"]
        for m in m1s:
            rs = [r for grp in U[m]["rows"] for r in grp]
            lines.append(f"| {m} | {rs[0].get('hint_cap')} | {rs[0].get('hint_type')} | {U[m]['solved'].mean():.1%} | "
                         f"${ctg(U[m]['cost'], U[m]['solved']):.4f} | {U[m]['abr'].mean():.1%} | "
                         f"{np.mean([r.get('hint_truncated', False) for r in rs]):.0%} | "
                         f"{np.mean([r.get('hint_contains_code', False) for r in rs]):.0%} |")
        md += ["\n## 7. Hint-length / hint-type ablation (factors isolated)\n", "\n".join(lines)]

    # price sensitivity
    ratios = [float(x) for x in a.price_ratios.split(",") if x]
    if ratios:
        lines = ["| strong/weak price ratio | " + " | ".join(methods) + " |", "|---|" + "---|" * len(methods)]
        for R in ratios:
            _, UR = build_units(rows, Tariff(base, {}, R), include_initial)
            cells = []
            for m in methods:
                g = ctg(UR[m]["cost"], UR[m]["solved"])
                cells.append(f"${g:.4f}" if math.isfinite(g) else "inf")
            lines.append(f"| {R:g}x | " + " | ".join(cells) + " |")
        md += ["\n## 8. Cost-to-Green under other tariffs (weak price fixed, strong scaled)\n", "\n".join(lines)]

    plotted = pareto_plot(U, methods, out_dir / "pareto.png", idx)
    if plotted:
        md.append("\n![pareto](pareto.png)\n")
    (out_dir / "analysis.md").write_text("\n".join(md), encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps({"verdict": verdict, "methods": summ}, indent=2, default=float),
                                          encoding="utf-8")
    print("\n".join(md))
    print(f"\nwritten: {out_dir / 'analysis.md'}, summary.json" + (", pareto.png" if plotted else ""))


if __name__ == "__main__":
    main()
