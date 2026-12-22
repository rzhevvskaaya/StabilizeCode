"""Stage 2 - run B1 / B2 / B2eq / B3 / M1 (+ hint ablations) on the fixed failure set.

Resumable: rows already present in results.jsonl (task, sample, seed, method) are skipped, and every
LLM call is cached, so you can Ctrl-C and restart without paying twice.

Output: <out>/results.jsonl  (one row per task x seed x method; raw token counts + cost at the
configured tariff; the analysis can re-price everything).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hybrid_repair.collect_failures import build_clients  # noqa: E402
from hybrid_repair.config import ExperimentConfig  # noqa: E402
from hybrid_repair.problems import load_problems  # noqa: E402
from hybrid_repair.evaluate import evaluate_code  # noqa: E402
from hybrid_repair.methods import Ctx, Outcome, run_all  # noqa: E402
from hybrid_repair.prompts import PROMPT_VERSION  # noqa: E402

ALL_METHODS = ["B1", "B2", "B2eq", "B3", "M1"]


def _row(ctx: Ctx, out: Outcome, failure: dict, weak, strong) -> dict:
    usage = []
    for purpose, call in out.calls:
        cl = strong if call.role == "strong" else weak
        usage.append({"purpose": purpose, "role": call.role, "in": call.input_tokens,
                      "out": call.output_tokens, "usd": round(cl.spec.pricing.cost(call.input_tokens, call.output_tokens), 8),
                      "truncated": call.truncated, "cached": call.cached})
    return {
        "task_id": failure["task_id"], "sample": failure["sample"], "seed": ctx.seed, "method": out.method,
        "solved": out.final.solved, "dev_pass": out.final.dev_pass, "hold_pass": out.final.hold_pass,
        "dev_frac": out.final.dev_frac, "usage": usage,
        "repair_usd": round(sum(u["usd"] for u in usage), 8),
        "initial_usd": round(weak.spec.pricing.cost(failure["initial_usage"]["in"], failure["initial_usage"]["out"]), 8),
        "pass_band": failure["pass_band"], "failure_type": failure["failure_type"],
        "orig_dev_frac": failure["dev_pass_frac"], "initial": failure["initial_usage"],
        "final_code": out.final.code, **out.extra,
        "prompt_version": PROMPT_VERSION,
        "models": {"weak": weak.spec.model, "strong": strong.spec.model},
        "prices": {"weak": vars(weak.spec.pricing), "strong": vars(strong.spec.pricing)},
    }


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "output" / "hybrid"))
    ap.add_argument("--methods", default=",".join(ALL_METHODS), help=f"subset of {ALL_METHODS}")
    ap.add_argument("--hint-tokens", type=int, default=75, help="reviewer hard cap for the primary M1")
    ap.add_argument("--hint-type", choices=["localize", "action"], default="localize")
    ap.add_argument("--hint-grid", default="", help="ablation: comma list of caps, e.g. 50,150,300")
    ap.add_argument("--hint-types", default="localize,action", help="types used in the ablation grid")
    ap.add_argument("--b2-k", type=int, default=3)
    ap.add_argument("--weak-temperature", type=float, default=0.7)
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--n-dev", type=int, default=5)
    ap.add_argument("--limit-failures", type=int, default=None)
    ap.add_argument("--no-feedback-for-repairer", action="store_true",
                    help="M1 weak repairer sees ONLY the reviewer hint, not the test digest")
    ap.add_argument("--mock", action="store_true")
    a = ap.parse_args(argv)

    cfg = ExperimentConfig(out_dir=Path(a.out), hint_tokens=a.hint_tokens, hint_type=a.hint_type,
                           b2_k=a.b2_k, weak_temperature=a.weak_temperature, seeds=a.seeds,
                           n_dev_tests=a.n_dev, repair_sees_feedback=not a.no_feedback_for_repairer,
                           mock=a.mock)
    methods = {m.strip() for m in a.methods.split(",") if m.strip()}
    if "B2eq" in methods:
        methods.add("M1")  # B2eq's budget is M1's measured cost
    hint_grid = []
    if a.hint_grid:
        caps = [int(x) for x in a.hint_grid.split(",")]
        types = a.hint_types.split(",")
        hint_grid = [(t, n) for t in types for n in caps] + [(cfg.hint_type, cfg.hint_tokens)]

    fpath = cfg.out_dir / "failures.jsonl"
    if not fpath.exists():
        sys.exit(f"{fpath} not found - run collect_failures.py first")
    failures = [json.loads(x) for x in fpath.read_text(encoding="utf-8").splitlines() if x.strip()]
    if a.limit_failures:
        failures = failures[: a.limit_failures]

    problems = load_problems(cfg.n_dev_tests, None, cache_dir=cfg.out_dir, timeout_s=cfg.per_test_timeout_s,
                             mem_limit_mb=cfg.mem_limit_mb)
    weak, strong = build_clients(cfg, problems)

    rpath = cfg.out_dir / "results.jsonl"
    done = set()
    if rpath.exists():
        for line in rpath.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                done.add((r["task_id"], r["sample"], r["seed"], r["method"]))

    wanted_names = lambda: {m for m in methods if m not in ("M1",)} | (  # noqa: E731
        {"M1"} | {f"M1_{t}_{n}" for t, n in hint_grid if (t, n) != (cfg.hint_type, cfg.hint_tokens)}
        if "M1" in methods else set())

    total = len(failures) * cfg.seeds
    k = 0
    with open(rpath, "a", encoding="utf-8") as out:
        for fail in failures:
            prob = problems[fail["task_id"]]
            failed_ev = evaluate_code(prob, fail["code"], cfg, run_holdout=False, raw_llm_output=False)
            for seed in range(cfg.seeds):
                k += 1
                if all((fail["task_id"], fail["sample"], seed, m) in done for m in wanted_names()):
                    continue
                ctx = Ctx(cfg, weak, strong, prob, failed_ev, seed)
                outcomes = run_all(ctx, hint_grid, methods)
                line = []
                for o in outcomes:
                    key = (fail["task_id"], fail["sample"], seed, o.method)
                    if key in done:
                        continue
                    row = _row(ctx, o, fail, weak, strong)
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    line.append(f"{o.method}:{'OK' if o.final.solved else '--'}${row['repair_usd']:.4f}")
                out.flush()
                print(f"[{k}/{total}] {fail['task_id']:<14} s{seed} " + "  ".join(line))
    print(f"\nresults -> {rpath}\nnext: python hybrid_repair/analyze.py --out {cfg.out_dir}")


if __name__ == "__main__":
    main()
