"""Stage 1 - build the fixed set of failed weak-model solutions (the 'paired' design).

For every HumanEval+ task the weak model generates one solution (temperature 0 by default, so the
set is reproducible). Solutions that FAIL the public dev tests are kept (so a feedback signal exists
for every method) until ``--n-failures`` are collected. ``--samples-per-task > 1`` draws more
samples per task at ``--gen-temperature`` > 0 if HumanEval+ alone yields too few failures
(each sample is a separate failure row; the analysis clusters by task).

Output: <out>/failures.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hybrid_repair import prompts as P  # noqa: E402
from hybrid_repair.config import ExperimentConfig, load_model_specs  # noqa: E402
from hybrid_repair.problems import load_problems  # noqa: E402
from hybrid_repair.evaluate import evaluate_code  # noqa: E402
from hybrid_repair.llm_client import LLMClient  # noqa: E402
from hybrid_repair.mock_backend import MockBackend  # noqa: E402


def build_clients(cfg: ExperimentConfig, problems=None):
    weak_spec, strong_spec = load_model_specs(mock=cfg.mock)
    mock = MockBackend(problems) if cfg.mock else None
    return (LLMClient(weak_spec, cfg.cache_path, mock_backend=mock),
            LLMClient(strong_spec, cfg.cache_path, mock_backend=mock))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "output" / "hybrid"))
    ap.add_argument("--n-failures", type=int, default=50)
    ap.add_argument("--limit", type=int, default=None, help="only the first N HumanEval+ tasks")
    ap.add_argument("--n-dev", type=int, default=5, help="public dev tests per task")
    ap.add_argument("--gen-temperature", type=float, default=0.0)
    ap.add_argument("--samples-per-task", type=int, default=1)
    ap.add_argument("--mock", action="store_true", help="fake LLMs, no API calls")
    a = ap.parse_args(argv)

    cfg = ExperimentConfig(out_dir=Path(a.out), n_failures=a.n_failures, n_dev_tests=a.n_dev,
                           gen_temperature=a.gen_temperature, mock=a.mock)
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    problems = load_problems(cfg.n_dev_tests, a.limit, cache_dir=cfg.out_dir, timeout_s=cfg.per_test_timeout_s,
                             mem_limit_mb=cfg.mem_limit_mb)
    weak, _ = build_clients(cfg, problems)

    path = cfg.out_dir / "failures.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    done = {(r["task_id"], r["sample"]) for r in rows}
    n_tried = n_pass = 0
    print(f"weak model: {weak.spec.model}   tasks: {len(problems)}   target failures: {cfg.n_failures}")

    with open(path, "a", encoding="utf-8") as out:
        for sample in range(a.samples_per_task):
            for tid, prob in problems.items():
                if len(rows) >= cfg.n_failures:
                    break
                if (tid, sample) in done:
                    continue
                call = weak.chat(P.GEN_SYSTEM, P.gen_user(prob.prompt), temperature=cfg.gen_temperature,
                                 max_tokens=cfg.gen_max_tokens, seed=10_000 + sample)
                ev = evaluate_code(prob, call.text, cfg)
                n_tried += 1
                if ev.solved:
                    n_pass += 1
                    continue
                if ev.dev_pass:  # fails only hidden tests => no public feedback => not usable here
                    continue
                row = {
                    "task_id": tid, "sample": sample, "code": ev.code, "digest": ev.digest,
                    "initial_usage": call.usage(), "initial_truncated": call.truncated,
                    **ev.category, "dev_hash": ev.dev_hash,
                }
                rows.append(row)
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                print(f"  fail {len(rows):>3}/{cfg.n_failures}  {tid:<14} {ev.category['failure_type']:<14} "
                      f"dev-pass {ev.category['dev_pass_frac']:.0%}")
            if len(rows) >= cfg.n_failures:
                break

    if n_tried:
        print(f"\nweak-model solve rate on tried tasks: {n_pass}/{n_tried}  "
              f"-> {len(rows)} usable failures saved to {path}")
    if len(rows) < cfg.n_failures:
        print("WARNING: fewer failures than requested; raise --samples-per-task / --gen-temperature.")


if __name__ == "__main__":
    main()
