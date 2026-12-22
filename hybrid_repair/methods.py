"""The four compared methods (+ cost-matched resampling and the hint-ablation variants).

All methods start from the SAME failed program of the weak model (paired design) and see the same
public-test digest. Every LLM call is logged with its role and token counts; the final code is
scored on the hidden holdout tests.

  B1   Cheap Self-Repair          weak model, sees failed code + dev digest
  B2   Blind Resampling (k)       weak model, regenerates from scratch (no access to old code);
                                  public tests only used to pick which sample to submit / stop early
  B2eq Blind Resampling (=cost)   same, but sampling continues until the money spent equals what
                                  M1 spent on this very task (cost-matched baseline)
  B3   Direct Strong Repair       strong model rewrites the full program
  M1   Strong Reviewer -> Cheap   strong model writes a hint (hard cap N tokens, no code),
                                  weak model applies it
"""

from __future__ import annotations

from dataclasses import dataclass, field

from hybrid_repair import prompts as P
from hybrid_repair.anchor import anchor_metrics
from hybrid_repair.config import ExperimentConfig
from hybrid_repair.problems import Problem
from hybrid_repair.evaluate import Eval, evaluate_code
from hybrid_repair.llm_client import LLMCall, LLMClient


@dataclass
class Ctx:
    cfg: ExperimentConfig
    weak: LLMClient
    strong: LLMClient
    problem: Problem
    failed: Eval  # the failed program all methods start from
    seed: int = 0


@dataclass
class Outcome:
    method: str
    final: Eval
    calls: list[tuple[str, LLMCall]] = field(default_factory=list)  # (purpose, call)
    extra: dict = field(default_factory=dict)


# --------------------------------------------------------------------------------------------
def _weak_call(ctx: Ctx, system: str, user: str, seed_off: int = 0, max_tokens: int | None = None) -> LLMCall:
    return ctx.weak.chat(system, user, temperature=ctx.cfg.weak_temperature,
                         max_tokens=max_tokens or ctx.cfg.repair_max_tokens,
                         seed=ctx.seed * 1000 + seed_off)


def _usd(client: LLMClient, call: LLMCall) -> float:
    return client.spec.pricing.cost(call.input_tokens, call.output_tokens)


def _finish(ctx: Ctx, name: str, final: Eval, calls, extra=None) -> Outcome:
    extra = dict(extra or {})
    extra.update(anchor_metrics(ctx.failed.code, final.code, ctx.failed.dev_hash, final.dev_hash,
                                ctx.cfg.anchor_tau))
    return Outcome(name, final, calls, extra)


# --------------------------------------------------------------------------------------------
def b1_cheap_self_repair(ctx: Ctx) -> Outcome:
    user = P.self_repair_user(ctx.problem.prompt, ctx.failed.code, ctx.failed.digest)
    call = _weak_call(ctx, P.SELF_REPAIR_SYSTEM, user)
    ev = evaluate_code(ctx.problem, call.text, ctx.cfg)
    return _finish(ctx, "B1", ev, [("repair", call)], {"truncated": call.truncated})


def blind_resample(ctx: Ctx, name: str, max_k: int, budget_usd: float | None = None) -> Outcome:
    """Fresh weak generations (same prompt as the very first attempt). Stops at the first sample that
    is green on the PUBLIC tests; submits the best-by-public-tests sample otherwise."""
    calls: list[tuple[str, LLMCall]] = []
    evals: list[Eval] = []
    spent = 0.0
    for j in range(max_k):
        if budget_usd is not None and j >= 1 and spent + _usd(ctx.weak, calls[-1][1]) > budget_usd:
            break
        call = _weak_call(ctx, P.RESAMPLE_SYSTEM, P.gen_user(ctx.problem.prompt), seed_off=j + 1,
                          max_tokens=ctx.cfg.gen_max_tokens)
        calls.append((f"resample_{j + 1}", call))
        spent += _usd(ctx.weak, call)
        ev = evaluate_code(ctx.problem, call.text, ctx.cfg, run_holdout=False)
        evals.append(ev)
        if ev.dev_pass:
            break
    best = max(range(len(evals)), key=lambda i: (evals[i].dev_pass, evals[i].dev_frac, -i))
    final = evals[best]
    if final.dev_pass:  # holdout only for the one submitted program
        final = evaluate_code(ctx.problem, final.code, ctx.cfg, raw_llm_output=False)
    return _finish(ctx, name, final, calls, {"n_samples": len(calls), "selected": best + 1})


def b3_direct_strong_repair(ctx: Ctx) -> Outcome:
    user = P.strong_repair_user(ctx.problem.prompt, ctx.failed.code, ctx.failed.digest)
    call = ctx.strong.chat(P.STRONG_REPAIR_SYSTEM, user, temperature=ctx.cfg.strong_temperature,
                           max_tokens=ctx.cfg.strong_repair_max_tokens)
    ev = evaluate_code(ctx.problem, call.text, ctx.cfg)
    return _finish(ctx, "B3", ev, [("strong_repair", call)], {"truncated": call.truncated})


def m1_reviewer_then_cheap_repair(ctx: Ctx, name: str, hint_tokens: int, hint_type: str) -> Outcome:
    rv_user = P.reviewer_user(ctx.problem.prompt, ctx.failed.code, ctx.failed.digest)
    review = ctx.strong.chat(P.reviewer_system(hint_type, hint_tokens), rv_user,
                             temperature=ctx.cfg.strong_temperature, max_tokens=hint_tokens)  # HARD cap
    hint = review.text.strip()
    digest = ctx.failed.digest if ctx.cfg.repair_sees_feedback else None
    user = P.hinted_repair_user(ctx.problem.prompt, ctx.failed.code, hint, digest)
    repair = _weak_call(ctx, P.HINTED_REPAIR_SYSTEM, user)
    ev = evaluate_code(ctx.problem, repair.text, ctx.cfg)
    extra = {"hint": hint, "hint_tokens_out": review.output_tokens, "hint_truncated": review.truncated,
             "hint_type": hint_type, "hint_cap": hint_tokens,
             "hint_contains_code": "```" in hint or "def " in hint}
    return _finish(ctx, name, ev, [("review", review), ("repair", repair)], extra)


def run_all(ctx: Ctx, hint_grid: list[tuple[str, int]], include: set[str]) -> list[Outcome]:
    """Run the selected methods on one failure. ``hint_grid`` = extra (type, tokens) ablations."""
    cfg = ctx.cfg
    primary = (cfg.hint_type, cfg.hint_tokens)
    outs: dict[str, Outcome] = {}
    if "B1" in include:
        outs["B1"] = b1_cheap_self_repair(ctx)
    if "B2" in include:
        outs["B2"] = blind_resample(ctx, "B2", cfg.b2_k)
    if "B3" in include:
        outs["B3"] = b3_direct_strong_repair(ctx)
    if "M1" in include:
        outs["M1"] = m1_reviewer_then_cheap_repair(ctx, "M1", cfg.hint_tokens, cfg.hint_type)
        for (t, n) in hint_grid:
            if (t, n) == primary:
                continue
            nm = f"M1_{t}_{n}"
            outs[nm] = m1_reviewer_then_cheap_repair(ctx, nm, n, t)
    if "B2eq" in include and "M1" in outs:
        m1_cost = sum(_usd(ctx.strong if purpose == "review" else ctx.weak, c) for purpose, c in outs["M1"].calls)
        outs["B2eq"] = blind_resample(ctx, "B2eq", cfg.b2_eq_max_k, budget_usd=m1_cost)
        outs["B2eq"].extra["budget_usd"] = m1_cost
    return list(outs.values())
