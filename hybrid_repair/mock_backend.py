"""Deterministic fake LLM backend for dry runs (``--mock``). NO scientific value - it only lets you
exercise the whole harness (sandbox, accounting, analysis) without API keys or spending money.

It "solves" a task by returning the canonical solution with probability ``p`` (depending on the
type of request) and otherwise returns a mutated / broken program.
"""

from __future__ import annotations

import hashlib
import random
import re

from hybrid_repair import prompts as P
from hybrid_repair.config import ModelSpec
from hybrid_repair.problems import Problem
from hybrid_repair.llm_client import LLMCall, _approx_tokens

# success probability of each request type in the fake world
P_GEN, P_SELF, P_HINT, P_STRONG = 0.55, 0.20, 0.60, 0.92


class MockBackend:
    def __init__(self, problems: dict[str, Problem]):
        self.by_entry = {p.entry_point: p for p in problems.values()}

    def _problem(self, text: str) -> Problem:
        for m in re.finditer(r"def\s+(\w+)\s*\(", text):
            if m.group(1) in self.by_entry:
                return self.by_entry[m.group(1)]
        raise RuntimeError("mock backend: cannot identify the task in the prompt")

    @staticmethod
    def _rng(*parts) -> random.Random:
        return random.Random(int(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12], 16))

    @staticmethod
    def _mutate(code: str, rng: random.Random) -> str:
        kind = rng.choice(["op", "op", "stub", "syntax"])
        if kind == "syntax":
            return code.replace(":", "", 1)
        if kind == "stub":
            m = re.search(r"def\s+\w+\(.*\).*:", code)
            return code[: m.end()] + "\n    return None\n" if m else code
        for a, b in (("<", "<="), (" + ", " - "), (">", ">="), ("==", "!="), (" * ", " + ")):
            idx = code.find(a, code.find("def "))
            if idx != -1:
                return code[:idx] + b + code[idx + len(a):]
        return code + "\n    return None\n"

    def complete(self, spec: ModelSpec, system: str, user: str, temperature: float,
                 max_tokens: int, seed) -> LLMCall:
        prob = self._problem(user)
        rng = self._rng(spec.role, system, user, temperature, seed)
        tin = _approx_tokens(system + user)
        finish = "stop"

        if system.startswith("You are a strong code reviewer"):
            text = ("The bug is in the main comparison/return logic: the output for the failing public "
                    "test does not match the specification; re-check the boundary condition and the "
                    "return value computed on that path against the docstring examples.")
        else:
            if system == P.GEN_SYSTEM:
                p = P_GEN
            elif system == P.SELF_REPAIR_SYSTEM:
                p = P_SELF
            elif system == P.HINTED_REPAIR_SYSTEM:
                p = P_HINT
            else:
                p = P_STRONG
            code = prob.canonical_code
            text = code if rng.random() < p else self._mutate(code, rng)

        tout = _approx_tokens(text)
        if tout > max_tokens:
            text, tout, finish = text[: max_tokens * 4], max_tokens, "length"
        return LLMCall(spec.role, spec.model, text, tin, tout, finish)
