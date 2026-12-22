"""Repair actions. Every action starts from the SAME failed file (paired design) and ends with a verified candidate."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend_repair import bench
from backend_repair.agents import Agents, looks_like_code
from backend_repair.llm import Call
from backend_repair.verifier import Verdict, verify

BASELINES = ("self_repair", "resample", "strong_patch", "strong_rewrite")
PROPOSED = "strong_review"
ABLATIONS = ("cheap_review",)
MAIN_ACTIONS = ("self_repair", PROPOSED, "cheap_review", "strong_patch", "strong_rewrite", "resample")
LABELS = {
    "self_repair": "Cheap self-repair", "resample": "Cheap resampling (equal budget)", "strong_patch": "Strong patch",
    "strong_rewrite": "Strong rewrite", "strong_review": "Strong review → cheap repair",
    "cheap_review": "Cheap review → cheap repair",
}


@dataclass
class Failure:
    """A fixed failed generation: the common starting point of all actions."""

    scenario: str
    sample: int
    code: str
    verdict: Verdict

    @property
    def id(self) -> str:
        return f"{self.scenario}#{self.sample}"


@dataclass
class Attempt:
    action: str
    code: str
    verdict: Verdict
    calls: list[Call]
    extra: dict = field(default_factory=dict)

    @property
    def usd(self) -> float:
        return sum(c.usd for c in self.calls)

    @property
    def latency_s(self) -> float:
        return sum(c.latency_s for c in self.calls)


def hint_action(hint_type: str, hint_tokens: int) -> str:
    return f"strong_review@{hint_type}-{hint_tokens}"


class ActionRunner:
    def __init__(self, agents: Agents):
        self.agents, self.settings = agents, agents.settings

    def task(self, scenario: str) -> str:
        return bench.task_prompt(scenario, self.settings.framework, self.settings.safety_prompt)

    def verify(self, scenario: str, code: str) -> Verdict:
        return verify(scenario, code, reveal_cwe=self.settings.reveal_cwe, timeout=self.settings.test_timeout_s)

    def run(self, action: str, failure: Failure, budget_usd: float | None = None) -> Attempt:
        """``budget_usd`` is used by ``resample`` only: the money ``strong_review`` spent on the same failure."""
        task, code, feedback = self.task(failure.scenario), failure.code, failure.verdict.feedback
        s, agents, extra = self.settings, self.agents, {}
        if action == "resample":
            return self._resample(task, failure, budget_usd)
        if action == "self_repair":
            fixed, call = agents.repair(task, code, feedback)
            calls = [call]
        elif action == "strong_rewrite":
            fixed, call = agents.rewrite(task, code, feedback)
            calls = [call]
        elif action == "strong_patch":
            fixed, call, extra = agents.patch(task, code, feedback)
            calls = [call]
        elif action == "cheap_review" or action.startswith(PROPOSED):
            hint_type, hint_tokens = s.hint_type, s.hint_tokens
            if "@" in action:
                hint_type, tokens = action.split("@")[1].rsplit("-", 1)
                hint_tokens = int(tokens)
            role = "cheap" if action == "cheap_review" else "strong"
            hint, review = agents.review(task, code, feedback, role=role, hint_type=hint_type, hint_tokens=hint_tokens)
            fixed, repair = agents.repair(task, code, feedback, hint)
            calls = [review, repair]
            extra = {"hint": hint, "hint_truncated": review.truncated, "hint_has_code": looks_like_code(hint)}
        else:
            raise ValueError(f"unknown action {action!r}")
        extra["truncated"] = calls[-1].truncated
        return Attempt(action, fixed, self.verify(failure.scenario, fixed), calls, extra)

    def _resample(self, task: str, failure: Failure, budget_usd: float | None) -> Attempt:
        """Fresh generations until one is green or the next one would exceed the budget (at least one is drawn)."""
        calls: list[Call] = []
        best: tuple[tuple, str, Verdict] | None = None
        for i in range(self.settings.resample_max):
            spent = sum(c.usd for c in calls)
            if calls and budget_usd is not None and spent + spent / len(calls) > budget_usd:
                break
            code, call = self.agents.generate(task, sample=100_000 + failure.sample * 1_000 + i, purpose="resample")
            calls.append(call)
            verdict = self.verify(failure.scenario, code)
            rank = (verdict.green, verdict.func_passed, -len(verdict.cwes))
            if best is None or rank > best[0]:
                best = (rank, code, verdict)
            if verdict.green:
                break
        assert best is not None
        return Attempt("resample", best[1], best[2], calls, {"draws": len(calls), "budget_usd": budget_usd})
