"""Evaluate one candidate program: dev tests (feedback) + hidden holdout tests (final score)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import ast
import re

from stabilization_loop.reasoning import has_reasoning_artifacts, remove_reasoning_tags  # original helpers

from hybrid_repair.config import ExperimentConfig
from hybrid_repair.problems import Problem
from hybrid_repair.sandbox import SandboxResult, run_inputs
from hybrid_repair.taxonomy import classify


@dataclass
class Eval:
    code: str
    dev: SandboxResult
    dev_pass: bool
    dev_frac: float
    dev_hash: str  # fingerprint of the outputs on dev tests (for behaviour-change detection)
    digest: str  # feedback shown to models; built ONLY from dev tests
    category: dict = field(default_factory=dict)
    hold_pass: bool | None = None  # None = not run (dev failed => cannot be solved anyway)

    @property
    def solved(self) -> bool:
        """Full HumanEval+ correctness: all dev tests AND all hidden holdout tests."""
        return bool(self.dev_pass and self.hold_pass)


_FENCE = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_program(text: str) -> str:
    """Raw model output -> Python source.

    NOTE: deliberately NOT ``stabilization_loop.validation.extract_code_block``: its fallback
    (``_extract_python_lines``) stops at the first prose-looking line, which truncates any program
    that contains a docstring - and HumanEval prompts have long docstrings that models echo back.
    """
    text = remove_reasoning_tags(text)
    blocks = _FENCE.findall(text)
    if blocks:
        return max(blocks, key=len).rstrip()
    if "```" in text:  # unterminated fence (truncated answer)
        text = text.split("```", 1)[1]
        text = text.split("\n", 1)[1] if "\n" in text else ""
    return text.strip("\n").rstrip()


def validate_program(code: str, entry_point: str) -> tuple[bool, str, str]:
    """-> (ok, failure_type, message). Same gates as the original pipeline: code present, syntax, symbol."""
    if not code.strip():
        return False, "NO_CODE_EXTRACTED", "The model did not return Python code."
    if has_reasoning_artifacts(code):
        return False, "NON_CODE_OUTPUT", "The answer contains markdown / reasoning tags instead of raw Python."
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, "SYNTAX_ERROR", f"SyntaxError at line {exc.lineno}: {exc.msg}"
    names = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    if entry_point not in names:
        return False, "MISSING_SYMBOL", f"Expected top-level function '{entry_point}' not found (found: {sorted(names)})"
    return True, "PASSED", ""


def _repr(x, n: int) -> str:
    s = repr(x)
    return s if len(s) <= n else s[:n] + "..."


def make_digest(problem: Problem, res: SandboxResult, cfg: ExperimentConfig) -> str:
    """Compact, deterministic pytest-like feedback from the dev tests only."""
    if res.fatal:
        return f"The program could not be loaded: {res.fatal}"
    n = len(res.tests)
    bad = [t for t in res.tests if t["status"] != "pass"]
    lines = [f"{len(bad)} of {n} public tests failed."]
    for t in bad[: cfg.max_digest_tests]:
        i = t["i"]
        call = f"{problem.entry_point}({', '.join(_repr(a, cfg.max_repr_chars) for a in problem.dev_inputs[i])})"
        lines.append(f"- {call}")
        if t["status"] == "wrong":
            lines.append(f"    expected: {_repr(problem.dev_expected[i], cfg.max_repr_chars)}")
            lines.append(f"    got:      {t.get('got', '?')}")
        elif t["status"] == "error":
            where = f" (line {t['lineno']} of the solution)" if t.get("lineno") else ""
            lines.append(f"    raised {t.get('exc')}: {t.get('msg', '')}{where}")
        elif t["status"] == "timeout":
            lines.append(f"    timed out after {cfg.per_test_timeout_s:g}s")
        else:
            lines.append("    not executed")
    return "\n".join(lines)


def evaluate_code(problem: Problem, llm_text_or_code: str, cfg: ExperimentConfig, *,
                  run_holdout: bool = True, raw_llm_output: bool = True) -> Eval:
    code = extract_program(llm_text_or_code) if raw_llm_output else llm_text_or_code
    ok, vtype, vmsg = validate_program(code, problem.entry_point)

    if not ok:
        ftype = {"SYNTAX_ERROR": "SyntaxError", "MISSING_SYMBOL": "KeyError"}.get(vtype, "NoCode")
        dev = SandboxResult(tests=[], fatal=f"{vtype}: {vmsg}", fatal_type=ftype)
    else:
        dev = run_inputs(
            code, problem.entry_point, problem.dev_inputs, problem.dev_expected, problem.atol,
            per_test_timeout_s=cfg.per_test_timeout_s, total_timeout_s=cfg.total_timeout_s,
            mem_limit_mb=cfg.mem_limit_mb, max_repr=cfg.max_repr_chars,
        )

    dev_pass = dev.all_pass
    frac = dev.n_pass / len(dev.tests) if dev.tests else 0.0
    h = hashlib.sha1("|".join(t["got_hash"] for t in dev.tests).encode()).hexdigest()[:12] if dev.tests \
        else "fatal:" + (dev.fatal_type or "?")
    ev = Eval(code=code, dev=dev, dev_pass=dev_pass, dev_frac=frac, dev_hash=h,
              digest=make_digest(problem, dev, cfg), category=classify(dev, problem.entry_point))
    if dev_pass and run_holdout:
        hold = run_inputs(
            code, problem.entry_point, problem.hold_inputs, problem.hold_expected, problem.atol,
            per_test_timeout_s=cfg.per_test_timeout_s, total_timeout_s=cfg.total_timeout_s,
            mem_limit_mb=cfg.mem_limit_mb, stop_on_first_fail=True,
        )
        ev.hold_pass = hold.all_pass
    return ev
