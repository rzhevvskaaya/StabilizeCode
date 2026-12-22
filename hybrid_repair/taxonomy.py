"""Failure categorisation used for H1 / H3 (payoff of the reviewer by error category).

Two orthogonal labels per failing solution, both computed from *dev* tests only (i.e. from what a
real system could observe):

* ``pass_band``  : "0%"   (no dev test passes)      -> "gross" failures (H3 region)
                   "<50%" (some, but <50% pass)
                   ">=50%" (logic bugs with most public tests green) -> H1 region
* ``failure_type`` : NO_CODE | SYNTAX_ERROR | MISSING_SYMBOL | LOAD_ERROR | TIMEOUT | RUNTIME_ERROR | WRONG_ANSWER
                     (dominant failure among failing dev tests)
"""

from __future__ import annotations

from collections import Counter

from hybrid_repair.sandbox import SandboxResult


def pass_band(frac: float) -> str:
    if frac <= 0:
        return "0%"
    if frac < 0.5:
        return "<50%"
    return ">=50%"


def failure_type(res: SandboxResult, entry_point: str) -> str:
    if res.fatal_type == "SyntaxError" or res.fatal_type == "IndentationError":
        return "SYNTAX_ERROR"
    if res.fatal_type == "NoCode":
        return "NO_CODE"
    if res.fatal_type == "KeyError":  # ns[entry_point] lookup failed
        return "MISSING_SYMBOL"
    if res.fatal_type:
        return "LOAD_ERROR"
    bad = [t["status"] if t["status"] != "error" else "error:" + t.get("exc", "?") for t in res.tests
           if t["status"] != "pass"]
    if not bad:
        return "PASSED"
    kinds = Counter()
    for b in bad:
        if b == "wrong":
            kinds["WRONG_ANSWER"] += 1
        elif b == "timeout":
            kinds["TIMEOUT"] += 1
        else:
            kinds["RUNTIME_ERROR"] += 1
    return kinds.most_common(1)[0][0]


def classify(res: SandboxResult, entry_point: str) -> dict:
    n = len(res.tests)
    frac = (res.n_pass / n) if n else 0.0
    return {"dev_pass_frac": round(frac, 4), "pass_band": pass_band(frac),
            "failure_type": failure_type(res, entry_point)}
