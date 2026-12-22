"""The multi-agent system: generate -> verify -> route -> repair -> verify ... until green or out of budget."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend_repair.actions import ActionRunner, Attempt, Failure
from backend_repair.router import Router
from backend_repair.verifier import Verdict


@dataclass
class Solution:
    scenario: str
    green: bool
    usd: float
    latency_s: float
    code: str
    verdict: Verdict
    trace: list[dict] = field(default_factory=list)


def _better(a: Verdict, b: Verdict) -> bool:
    """Deliver the best verified candidate when nothing is green: more passing tests first, then fewer CWEs."""
    return (a.green, a.func_passed, -len(a.cwes)) > (b.green, b.func_passed, -len(b.cwes))


class Orchestrator:
    def __init__(self, runner: ActionRunner, router: Router):
        self.runner, self.router = runner, router

    def solve(self, scenario: str, budget_usd: float, sample: int = 0) -> Solution:
        code, call = self.runner.agents.generate(self.runner.task(scenario), sample)
        verdict = self.runner.verify(scenario, code)
        result = Solution(scenario, verdict.green, call.usd, call.latency_s, code, verdict)
        result.trace.append({"step": "generate", "usd": call.usd, "state": verdict.state, "cwes": verdict.cwes})
        failure, tried = Failure(scenario, sample, code, verdict), set()
        while not result.green:
            choice = self.router.choose(failure.verdict.state, tried, budget_usd - result.usd)
            if choice is None:
                result.trace.append({"step": "stop", "reason": "no untried action fits the remaining budget"})
                break
            tried.add(choice.action)
            attempt: Attempt = self.runner.run(choice.action, failure)
            result.usd += attempt.usd
            result.latency_s += attempt.latency_s
            if _better(attempt.verdict, result.verdict):
                result.code, result.verdict, result.green = attempt.code, attempt.verdict, attempt.verdict.green
            result.trace.append({"step": choice.action, "expected_p": round(choice.p, 3), "usd": attempt.usd,
                                 "state": attempt.verdict.state, "cwes": attempt.verdict.cwes,
                                 **({"hint": attempt.extra["hint"]} if "hint" in attempt.extra else {})})
        return result
