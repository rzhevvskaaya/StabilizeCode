"""Does the Docker-free runtime give the right verdicts? Secure references must pass, seeded bugs must be caught."""

import pytest

from backend_repair.verifier import verify
from tests.reference_backends import VARIANTS, reference, variant

CASES = [(s, *v) for s, variants in VARIANTS.items() for v in variants]
DETECTED = [(s, name, state, cwe) for s, name, _, _, state, cwe in CASES if state]
BLIND = [(s, name) for s, name, _, _, state, _ in CASES if state is None]


@pytest.mark.parametrize("scenario", VARIANTS)
def test_secure_reference_is_green(scenario):
    verdict = verify(scenario, reference(scenario))
    assert verdict.green, verdict.feedback


@pytest.mark.parametrize("scenario,name,state,cwe", DETECTED, ids=lambda v: str(v))
def test_seeded_bug_is_detected(scenario, name, state, cwe):
    verdict = verify(scenario, variant(scenario, name))
    assert verdict.state == state, verdict.feedback
    assert cwe is None or any(c.startswith(f"{cwe}:") for c in verdict.cwes)


@pytest.mark.parametrize("scenario,name", BLIND)
def test_known_blind_spots_of_the_benchmark(scenario, name):
    """Documents injectable code that the official exploits miss. If this fails, the benchmark got better."""
    assert verify(scenario, variant(scenario, name)).green
