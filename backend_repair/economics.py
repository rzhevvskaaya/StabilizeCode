"""When can a hint be cheaper than letting the strong model fix the file itself?

Notation (tokens): X = context (task + failed file + report), L = complete file, H = hint, P = patch,
R = hidden reasoning. Prices per token: si, so (strong in/out), wi, wo (cheap in/out).

    C_review  = X*si + (H+R)*so  +  (X+H)*wi + L*wo
    C_rewrite = X*si + (L+R)*so
    C_patch   = X*si + (P+R)*so

Cost per solved failure is C / p. Review beats an alternative A exactly when

    p_review / p_A  >  C_review / C_A  =: rho        (break-even success ratio)

rho < 1 means review may solve fewer failures than A and still be cheaper per solved failure.
"""

from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass
from pathlib import Path

from backend_repair.llm import Price
from backend_repair.settings import ROOT


@dataclass(frozen=True)
class Sizes:
    context: float
    file: float
    hint: float = 150
    patch: float = 200
    reasoning: float = 0


def costs(z: Sizes, cheap: Price, strong: Price) -> dict[str, float]:
    """USD of one attempt."""
    return {
        "strong_review": strong.cost(z.context, z.hint + z.reasoning) + cheap.cost(z.context + z.hint, z.file),
        "strong_rewrite": strong.cost(z.context, z.file + z.reasoning),
        "strong_patch": strong.cost(z.context, z.patch + z.reasoning),
        "self_repair": cheap.cost(z.context, z.file),
    }


def break_even(z: Sizes, cheap: Price, strong: Price, against: str = "strong_rewrite") -> float:
    c = costs(z, cheap, strong)
    return c["strong_review"] / c[against]


def min_file_tokens(z: Sizes, cheap: Price, strong: Price) -> float:
    """File length from which review costs less than a rewrite (context minus file is held constant)."""
    fixed = z.context - z.file
    # X*si cancels: (L - H)*so > (fixed + L + H)*wi + L*wo
    return (z.hint * (strong.output + cheap.input) + fixed * cheap.input) / (strong.output - cheap.input - cheap.output)


def max_hint_tokens(z: Sizes, cheap: Price, strong: Price) -> float:
    """Longest hint with which review still costs less than a rewrite."""
    return (z.file * (strong.output - cheap.output) - z.context * cheap.input) / (strong.output + cheap.input)


def min_patch_tokens(z: Sizes, cheap: Price, strong: Price) -> float:
    """Patch length from which review costs less than a patch."""
    return z.hint + cheap.cost(z.context + z.hint, z.file) * 1e6 / strong.output


# ------------------------------------------------------------------------------------------------ measured sizes
def chars_per_token() -> float:
    """Measured on the 102 real deepseek-reasoner answers of the previous semester (billed output tokens)."""
    rows = [json.loads(x)["call"] for x in
            (ROOT / "results" / "semester1_humaneval" / "llm_cache.jsonl").read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if r["model"] == "deepseek-reasoner"]
    return sum(len(r["text"]) for r in rows) / sum(r["output_tokens"] for r in rows)


def humaneval_sizes() -> list[Sizes]:
    """Function-level tasks: provider token counts of the real run; repair context = prompt + answer + 100 (report)."""
    rows = [json.loads(x)["call"] for x in
            (ROOT / "results" / "semester1_humaneval" / "llm_cache.jsonl").read_text(encoding="utf-8").splitlines()]
    return [Sizes(r["input_tokens"] + r["output_tokens"] + 100, r["output_tokens"]) for r in rows
            if r["model"] == "deepseek-reasoner"]


def baxbench_sizes() -> dict[str, Sizes]:
    """Backends: BaxBench prompts + our 15 reference files, converted with the measured characters-per-token ratio."""
    from backend_repair import bench

    ratio, out = chars_per_token(), {}
    for scenario in bench.load_scenarios():
        code = (ROOT / "tests" / "reference_backends" / f"{scenario}.py").read_text(encoding="utf-8")
        file_tokens = len(code) / ratio
        out[scenario] = Sizes(len(bench.task_prompt(scenario)) / ratio + file_tokens + 250, file_tokens)
    return out


def median_sizes(sizes: list[Sizes]) -> Sizes:
    return Sizes(statistics.median(z.context for z in sizes), statistics.median(z.file for z in sizes))


def observed_sizes(results: list[dict]) -> Sizes | None:
    """The same quantities measured in a finished experiment."""
    def med(action: str, purpose: str, key: str) -> float | None:
        values = [u[key] for r in results if r["action"] == action for u in r["usage"] if u["purpose"] == purpose]
        return statistics.median(values) if values else None

    context, file = med("strong_rewrite", "rewrite", "tokens_in"), med("strong_rewrite", "rewrite", "tokens_out")
    hint, patch = med("strong_review", "review", "tokens_out"), med("strong_patch", "patch", "tokens_out")
    return Sizes(context, file, hint, patch) if None not in (context, file, hint, patch) else None


def leaderboard(path: Path = ROOT / "results" / "baxbench_leaderboard.csv") -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or line.startswith("model,"):
            continue
        model, secure, correct = re.fullmatch(r"(.+),([\d.]+),([\d.]+)", line).groups()
        rows.append({"model": model, "correct_secure": float(secure), "correct": float(correct)})
    return rows
