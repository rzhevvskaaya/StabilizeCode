"""HumanEval+ loading with an explicit Dev / Holdout split.

* Dev tests  (public)  : the first ``n_dev`` *base* inputs. Shown to the models as feedback.
* Holdout tests (hidden): every remaining base input + all EvalPlus ``plus`` inputs. Used ONLY for
  the final pass@1 (never put into any prompt).

Expected outputs are produced by running the canonical solution once (in the sandbox) and cached
on disk, exactly as EvalPlus does.
"""

from __future__ import annotations

import base64
import json
import pickle
from dataclasses import dataclass, field
from pathlib import Path

from hybrid_repair.sandbox import run_inputs


@dataclass
class Problem:
    task_id: str
    prompt: str
    entry_point: str
    canonical_solution: str
    atol: float
    dev_inputs: list = field(default_factory=list)
    dev_expected: list = field(default_factory=list)
    hold_inputs: list = field(default_factory=list)
    hold_expected: list = field(default_factory=list)

    @property
    def canonical_code(self) -> str:
        return self.prompt + self.canonical_solution


def _load_raw() -> dict:
    try:
        from evalplus.data import get_human_eval_plus
    except ImportError as exc:  # pragma: no cover
        raise ImportError("pip install evalplus   (HumanEval+ dataset)") from exc
    return get_human_eval_plus()


def load_problems(
    n_dev: int = 5,
    limit: int | None = None,
    cache_dir: Path | None = None,
    timeout_s: float = 3.0,
    mem_limit_mb: int = 1024,
) -> dict[str, Problem]:
    raw = _load_raw()
    ids = sorted(raw, key=lambda t: int(t.split("/")[1]))
    if limit:
        ids = ids[:limit]

    cache_file = (cache_dir / f"expected_dev{n_dev}.json") if cache_dir else None
    cache: dict = {}
    if cache_file and cache_file.exists():
        cache = json.loads(cache_file.read_text())

    out: dict[str, Problem] = {}
    dirty = False
    for tid in ids:
        r = raw[tid]
        base, plus = list(r["base_input"]), list(r["plus_input"])
        n = min(n_dev, max(1, len(base) - 1))  # always leave >=1 base test for holdout
        dev_in, hold_in = base[:n], base[n:] + plus
        p = Problem(
            task_id=tid,
            prompt=r["prompt"],
            entry_point=r["entry_point"],
            canonical_solution=r["canonical_solution"],
            atol=r.get("atol") or 0,
            dev_inputs=dev_in,
            hold_inputs=hold_in,
        )
        if tid in cache:
            dec = lambda xs: [pickle.loads(base64.b64decode(x)) for x in xs]  # noqa: E731 (own cache)
            p.dev_expected, p.hold_expected = dec(cache[tid]["dev"]), dec(cache[tid]["hold"])
        else:
            res = run_inputs(
                p.canonical_code,
                p.entry_point,
                dev_in + hold_in,
                per_test_timeout_s=timeout_s,
                total_timeout_s=120,
                mem_limit_mb=mem_limit_mb,
            )
            if res.fatal or len(res.tests) != len(dev_in) + len(hold_in) or any(x["status"] != "pass" for x in res.tests):
                raise RuntimeError(f"canonical solution of {tid} failed in sandbox: {res.fatal or 'test error'}")
            b64 = [x["out_b64"] for x in res.tests]
            p.dev_expected = [pickle.loads(base64.b64decode(x)) for x in b64[:n]]
            p.hold_expected = [pickle.loads(base64.b64decode(x)) for x in b64[n:]]
            cache[tid] = {"dev": b64[:n], "hold": b64[n:]}
            dirty = True
        out[tid] = p

    if cache_file and dirty:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache))
    return out
