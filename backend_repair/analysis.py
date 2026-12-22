"""Turns ``results.jsonl`` into tables: overall, paired, by failure state, ablations, policies, break-even."""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from backend_repair import economics
from backend_repair.actions import LABELS, MAIN_ACTIONS, PROPOSED
from backend_repair.experiment import load_failures, read_jsonl, read_manifest, write_manifest
from backend_repair.router import ROUTABLE, Router
from backend_repair.settings import Settings
from backend_repair.stats import cluster_bootstrap, cost_to_green, holm, mcnemar_exact

MIN_GROUP = 8  # below this a subgroup is shown but never called a win


def _ctg(rows: list[dict]) -> float:
    return cost_to_green([r["usd"] for r in rows], [r["green"] for r in rows])


def _rate(rows: list[dict]) -> float:
    return sum(r["green"] for r in rows) / len(rows) if rows else math.nan


def _usd(x: float) -> str:
    return "never solved" if math.isinf(x) else f"${x * 1000:.2f}"


def _interval(lo: float, hi: float, fmt) -> str:
    return "n/a" if math.isnan(lo) else f"[{fmt(lo)}, {'inf' if math.isinf(hi) else fmt(hi)}]"


def _table(header: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def _pct(x: float) -> str:
    return f"{100 * x:.0f}%"


class Analysis:
    """Only failures on which every main action finished are compared (complete pairs)."""

    def __init__(self, out: Path, settings: Settings):
        self.out, self.settings = out, settings
        self.manifest = read_manifest(out)
        if self.manifest is None:
            write_manifest(out, settings)
            self.manifest = read_manifest(out)
        self.generations = read_jsonl(out / "generations.jsonl")
        self.all_rows = read_jsonl(out / "results.jsonl")
        by_failure: dict[str, dict[str, dict]] = defaultdict(dict)
        for r in self.all_rows:
            by_failure[r["failure"]][r["action"]] = r
        self.pairs = {f: a for f, a in by_failure.items() if all(m in a for m in MAIN_ACTIONS)}
        if not self.pairs:
            raise SystemExit("No failure has results for all actions yet. Run `repair` first.")
        self.n_failures = len(load_failures(out))

    def rows(self, action: str, failures: list[str] | None = None) -> list[dict]:
        return [self.pairs[f][action] for f in (failures or self.pairs) if action in self.pairs[f]]

    # -------------------------------------------------------------------------------------------- tables
    def generation(self) -> str:
        v = [g["verdict"] for g in self.generations]
        functional = sum(x["func_passed"] == x["func_total"] for x in v)
        green = sum(x["state"] == "GREEN" for x in v)
        states = defaultdict(int)
        for x in v:
            states[x["state"]] += 1
        rows = [[s, n, _pct(n / len(v))] for s, n in sorted(states.items(), key=lambda kv: -kv[1])]
        insecure = f"{_pct(1 - green / functional)} of the functionally correct ones are insecure" if functional else "none work"
        return (f"{len(v)} backends from `{self.settings.cheap.model}`: {_pct(functional / len(v))} functionally correct, "
                f"{_pct(green / len(v))} correct and secure ({insecure}).\n\n" + _table(["State", "n", "Share"], rows))

    def overall(self) -> tuple[str, dict]:
        table, data = [], {}
        for a in MAIN_ACTIONS:
            rows = self.rows(a)
            rate, ctg = _rate(rows), _ctg(rows)
            ci, ctg_ci = cluster_bootstrap(rows, _rate), cluster_bootstrap(rows, _ctg)
            was = [r for r in rows if r["was_functional"]]
            broke = f"{sum(not r['functional'] for r in was)}/{len(was)}"
            mean = statistics.mean(r["usd"] for r in rows)
            latency = statistics.median(r["latency_s"] for r in rows)
            data[a] = {"n": len(rows), "green": rate, "green_ci": ci, "usd": mean, "ctg": ctg, "ctg_ci": ctg_ci,
                       "latency_s": latency}
            table.append([LABELS[a], f"{_pct(rate)} {_interval(*ci, _pct)}", f"${mean * 1000:.2f}",
                          f"{_usd(ctg)} {_interval(*ctg_ci, _usd)}", f"{latency:.1f}", broke])
        head = ["Action", "Solved (95% CI)", "Cost per attempt, $/1000", "Cost per solved, $/1000 (95% CI)", "Median s",
                "Broke working features"]
        return _table(head, table), data

    def review_quality(self) -> str:
        """A review that is really code is not the treatment under study: show how often it happened."""
        parts = []
        for action in ("strong_review", "cheap_review"):
            rows = self.rows(action)
            code = sum(bool(r["extra"].get("hint_has_code")) for r in rows)
            parts.append(f"{LABELS[action]}: {code} of {len(rows)} reviews were code instead of a review")
        redone = self.manifest.get("redone")
        note = f" Re-run after a fix: {redone[-1]['actions']} on {redone[-1]['at']}." if redone else ""
        return "Check of the reviews. " + "; ".join(parts) + "." + note

    def _ratio_ci(self, a: str, b: str, failures: list[str]) -> tuple[float, float, float]:
        """Cost-to-green ratio a/b with a paired cluster bootstrap. Below 1: ``a`` is cheaper per solved failure."""
        joint = [{"scenario": self.pairs[f][a]["scenario"], "a": self.pairs[f][a], "b": self.pairs[f][b]} for f in failures]

        def ratio(rows: list[dict]) -> float:
            x, y = _ctg([r["a"] for r in rows]), _ctg([r["b"] for r in rows])
            return math.nan if math.isinf(x) and math.isinf(y) else x / y if not math.isinf(x) else math.inf

        return ratio(joint), *cluster_bootstrap(joint, ratio)

    def paired(self) -> tuple[str, dict]:
        failures, others = list(self.pairs), [a for a in MAIN_ACTIONS if a != PROPOSED]
        p = holm({a: mcnemar_exact([r["green"] for r in self.rows(PROPOSED)], [r["green"] for r in self.rows(a)])
                  for a in others})
        table, data = [], {}
        for a in others:
            joint = [{"scenario": self.pairs[f][a]["scenario"],
                      "d": self.pairs[f][PROPOSED]["green"] - self.pairs[f][a]["green"]} for f in failures]
            diff = statistics.mean(r["d"] for r in joint)
            ci = cluster_bootstrap(joint, lambda rows: statistics.mean(r["d"] for r in rows))
            ratio = self._ratio_ci(PROPOSED, a, failures)
            data[a] = {"diff": diff, "diff_ci": ci, "p_holm": p[a], "ctg_ratio": ratio[0], "ctg_ratio_ci": ratio[1:]}
            signed = lambda x: f"{100 * x:+.0f} pp"  # noqa: E731
            table.append([LABELS[a], f"{signed(diff)} {_interval(*ci, signed)}", f"{p[a]:.3f}",
                          f"{ratio[0]:.2f} {_interval(*ratio[1:], lambda x: f'{x:.2f}')}"])
        head = ["Review compared with", "Difference in solved share (95% CI)", "McNemar p (Holm)",
                "Cost-per-solved ratio (95% CI; <1 = review cheaper)"]
        return _table(head, table), data

    def applicability(self) -> tuple[str, list[dict]]:
        """The main result: in which states is review the cheapest way to a solved backend?

        "supported" needs at least MIN_GROUP failures from 3+ scenarios and an interval below 1 against the best rival.
        Subgroups are exploratory: intervals are not corrected for the number of groups.
        """
        groups: dict[str, list[str]] = defaultdict(list)
        sizes = sorted(a[PROPOSED]["code_chars"] for a in self.pairs.values())
        cut = sizes[len(sizes) // 2]
        for f, acts in self.pairs.items():
            r = acts[PROPOSED]
            groups[f"State: {r['state']}"].append(f)
            for cwe in {c.split(":")[0] for c in r["state_cwes"]}:
                groups[f"Defect: {cwe}"].append(f)
            groups[f"File: {'long' if r['code_chars'] >= cut else 'short'} (median {cut} characters)"].append(f)
        # Test of the break-even prediction: review should beat a patch only where the patch is long. The patch length is
        # known only after the fact, so this group explains the result; it cannot be used for routing.
        z = economics.observed_sizes(self.all_rows)
        if z is not None:
            limit = economics.min_patch_tokens(z, self.settings.cheap.price, self.settings.strong.price)
            for f, acts in self.pairs.items():
                long = acts["strong_patch"]["usage"][0]["tokens_out"] >= limit
                groups[f"Patch: {'longer' if long else 'shorter'} than the break-even ({limit:.0f} tokens)"].append(f)
        table, data = [], []
        for name, fs in sorted(groups.items(), key=lambda kv: (kv[0].split(":")[0] != "State", kv[0])):
            ctg = {a: _ctg(self.rows(a, fs)) for a in MAIN_ACTIONS}
            rival = min((a for a in MAIN_ACTIONS if a != PROPOSED), key=ctg.get)
            ratio = self._ratio_ci(PROPOSED, rival, fs)
            scenarios = len({f.split("#")[0] for f in fs})
            if len(fs) < MIN_GROUP or scenarios < 3:
                verdict = "too few cases"
            elif math.isnan(ratio[0]):
                verdict = "nobody solves"
            elif ratio[2] < 1:
                verdict = "review wins (supported)"
            elif ratio[1] > 1:
                verdict = "review loses (supported)"
            else:
                verdict = "review ahead, not proven" if ratio[0] < 1 else "review behind, not proven"
            data.append({"group": name, "n": len(fs), "scenarios": scenarios, "ctg": ctg, "best_rival": rival,
                         "ratio": ratio, "verdict": verdict})
            table.append([name, len(fs), _usd(ctg[PROPOSED]), f"{LABELS[rival]}: {_usd(ctg[rival])}",
                          f"{ratio[0]:.2f} {_interval(*ratio[1:], lambda x: f'{x:.2f}')}", verdict])
        head = ["Group", "n", "Review, $/1000 solved", "Best rival, $/1000 solved", "Ratio (95% CI)", "Verdict"]
        return _table(head, table), data

    def hints(self) -> str:
        names = sorted({r["action"] for r in self.all_rows if "@" in r["action"]})
        if not names:
            return "Not run. Use `python -m backend_repair repair --hint-grid`."
        complete = [f for f, a in self.pairs.items() if all(n in a for n in names)]
        table = []
        for name in names:
            rows = self.rows(name, complete)
            if not rows:
                continue
            tokens = statistics.median(r["usage"][0]["tokens_out"] for r in rows)
            cut = sum(bool(r["extra"].get("hint_truncated")) for r in rows)
            kind, cap = name.split("@")[1].rsplit("-", 1)
            code = sum(bool(r["extra"].get("hint_has_code")) for r in rows)
            table.append([kind, cap, len(rows), f"{tokens:.0f}", f"{cut}/{len(rows)}", f"{code}/{len(rows)}", _pct(_rate(rows)),
                          _usd(_ctg(rows))])
        return _table(["Content", "Limit, tokens", "n", "Median used", "Cut off", "Code instead of a review", "Solved",
                       "$/1000 solved"], table)

    # ------------------------------------------------------------------------------------------ policies
    def policies(self) -> tuple[str, list[dict]]:
        """Replay of routing policies. The router is fitted without the scenario it is evaluated on."""
        train = [{"scenario": r["scenario"], "action": a, "state": r["state"], "green": r["green"], "usd": r["usd"]}
                 for acts in self.pairs.values() for a, r in acts.items() if a in ROUTABLE]
        scenarios = sorted({r["scenario"] for r in train})
        routers = {s: Router.fit([r for r in train if r["scenario"] != s]) for s in scenarios}
        no_review = {s: Router.fit([r for r in train if r["scenario"] != s],
                                   [a for a in ROUTABLE if "review" not in a]) for s in scenarios}
        mean = {a: statistics.mean(r["usd"] for r in self.rows(a)) for a in ROUTABLE}

        def fixed(order):
            return lambda f, r: list(order)

        def routed(table):
            return lambda f, r: [e.action for e in table[r["scenario"]].plan(r["state"])]

        def pooled(f, r):
            return [e.action for e in routers[r["scenario"]].pooled]

        policies = {
            "Rewrite only": fixed(["strong_rewrite"]),
            "Patch, then rewrite": fixed(["strong_patch", "strong_rewrite"]),
            "Self-repair, then rewrite (usual cascade)": fixed(["self_repair", "strong_rewrite"]),
            "Self-repair, review, patch, rewrite (fixed)": fixed(["self_repair", "strong_review", "strong_patch", "strong_rewrite"]),
            "Router without state": pooled,
            "Router without review actions": routed(no_review),
            "Router (full system)": routed(routers),
        }
        budgets = [0.5, 1, 2, 4]
        unit, data = mean["strong_rewrite"], []
        for name, policy in policies.items():
            for b in budgets:
                rows = []
                for f, acts in self.pairs.items():
                    first, spent, green = acts[PROPOSED], 0.0, False
                    for action in policy(f, first):
                        if spent + mean[action] > b * unit * 1.001:
                            continue  # same rule as the online orchestrator: skip what is not expected to fit
                        spent, green = spent + acts[action]["usd"], acts[action]["green"]
                        if green:
                            break
                    rows.append({"scenario": first["scenario"], "usd": spent, "green": green})
                data.append({"policy": name, "budget": b, "green": _rate(rows), "green_ci": cluster_bootstrap(rows, _rate),
                             "usd": statistics.mean(r["usd"] for r in rows), "ctg": _ctg(rows)})
        table = []
        for name in policies:
            cells = [d for d in data if d["policy"] == name]
            table.append([name] + [f"{_pct(d['green'])} / {_usd(d['ctg'])}" if d["usd"] else "nothing fits" for d in cells])
        head = ["Policy"] + [f"Budget {b:g}x rewrite" for b in budgets]
        return _table(head, table) + "\n\nCells: solved share / $ per 1000 solved.", data

    # ---------------------------------------------------------------------------------------- break-even
    def breakeven(self) -> str:
        z = economics.observed_sizes(list(self.all_rows))
        if z is None:
            return "n/a"
        s, table = self.settings, []
        overall = {a: self.rows(a) for a in MAIN_ACTIONS}
        for rival in ("strong_rewrite", "strong_patch"):
            rho = statistics.mean(r["usd"] for r in overall[PROPOSED]) / statistics.mean(r["usd"] for r in overall[rival])
            observed = _rate(overall[PROPOSED]) / _rate(overall[rival]) if _rate(overall[rival]) else math.inf
            table.append([LABELS[rival], f"{economics.break_even(z, s.cheap.price, s.strong.price, rival):.2f}", f"{rho:.2f}",
                          f"{observed:.2f}", "review" if observed > rho else LABELS[rival]])
        sizes = (f"Median sizes in this run (tokens): context {z.context:.0f}, file {z.file:.0f}, hint {z.hint:.0f}, "
                 f"patch {z.patch:.0f}.")
        return sizes + "\n\n" + _table(["Rival", "Predicted break-even ratio", "Measured break-even ratio",
                                        "Observed success ratio", "Cheaper per solved"], table)

    # ------------------------------------------------------------------------------------------- report
    def report(self) -> Path:
        overall, overall_data = self.overall()
        paired, paired_data = self.paired()
        groups, group_data = self.applicability()
        policies, policy_data = self.policies()
        spent = sum(u["usd_billed"] for r in self.all_rows for u in r["usage"]) \
            + sum(g["usage"]["usd_billed"] for g in self.generations)
        mock = "> **MOCK RUN. The models are scripted and these numbers are invented. Do not cite them.**\n\n" \
            if self.manifest["mock"] else ""
        s = self.settings
        text = f"""# Results: {s.strong.model} as reviewer, {s.cheap.model} as executor

{mock}Complete pairs: **{len(self.pairs)}** of {self.n_failures} failures, {len({f.split('#')[0] for f in self.pairs})} scenarios.
Run started {self.manifest['created']}. API spending ${spent:.2f}. Prices: {s.prices_checked}.
Costs use list prices without cache discounts, so they do not depend on the order of calls. The cost of the failed first
generation is the same for all actions and is not included. Intervals: bootstrap over scenarios.

## 1. How often does the cheap model fail?

{self.generation()}

## 2. All repair actions on the same failures

{overall}

{self.review_quality()}

## 3. Strong review against each alternative

{paired}

## 4. Where does review pay off?

{groups}

Groups are exploratory and their intervals are not corrected for multiple comparisons.

## 5. Predicted and observed break-even

{self.breakeven()}

## 6. Hint length and content

{self.hints()}

## 7. Routing policies and the contribution of each component

{policies}
"""
        path = self.out / "REPORT.md"
        path.write_text(text, encoding="utf-8")
        (self.out / "summary.json").write_text(json.dumps(
            {"mock": self.manifest["mock"], "overall": overall_data, "paired": paired_data, "groups": group_data,
             "policies": policy_data}, indent=2, default=str), encoding="utf-8")
        Router.fit([{"action": a, "state": r["state"], "green": r["green"], "usd": r["usd"]}
                    for acts in self.pairs.values() for a, r in acts.items() if a in ROUTABLE]).save(self.out / "router.json")
        try:
            from backend_repair.figures import draw_results
        except ImportError:
            print("matplotlib is not installed: tables written, figures skipped")
        else:
            draw_results(self.out, overall_data, policy_data, group_data, self.manifest["mock"])
        return path
