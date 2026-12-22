"""Unit + smoke tests for the hybrid_repair experiment package (no API calls)."""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("openai", reason="semester-1 code needs requirements-hybrid.txt")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hybrid_repair import analyze  # noqa: E402
from hybrid_repair.anchor import ast_distance  # noqa: E402
from hybrid_repair.evaluate import extract_program, validate_program  # noqa: E402
from hybrid_repair.sandbox import run_inputs  # noqa: E402
from hybrid_repair.taxonomy import pass_band  # noqa: E402

GOOD = "def add(a, b):\n    return a + b\n"
INPUTS = [[1, 2], [3, 4], [0, 0]]
EXPECTED = [3, 7, 0]


def run(code, **kw):
    return run_inputs(code, "add", INPUTS, EXPECTED, 0.0, per_test_timeout_s=kw.pop("t", 2), **kw)


# ----------------------------------------------------------------------------- sandbox
def test_sandbox_pass():
    assert run(GOOD).all_pass


def test_sandbox_wrong_and_error_and_syntax():
    r = run("def add(a, b):\n    return a - b\n")
    assert [t["status"] for t in r.tests] == ["wrong", "wrong", "pass"]
    r = run("def add(a, b):\n    return a[0]\n")
    assert r.tests[0]["status"] == "error" and r.tests[0]["exc"] == "TypeError"
    r = run("def add(:\n")
    assert r.fatal_type == "SyntaxError" and not r.tests
    r = run("def other(a, b):\n    return 1\n")
    assert r.fatal_type == "KeyError"


def test_sandbox_timeout_marks_test_and_continues():
    code = "def add(a, b):\n    if a == 1:\n        while True: pass\n    return a + b\n"
    r = run(code, t=0.5)
    assert [t["status"] for t in r.tests] == ["timeout", "pass", "pass"]


def test_sandbox_float_tolerance_and_stop_on_first_fail():
    r = run_inputs("def f(x):\n    return x * 1.0000000001\n", "f", [[1.0]], [1.0], 0.0)
    assert r.all_pass
    r = run("def add(a, b):\n    return 0\n", stop_on_first_fail=True)
    assert len(r.tests) == 1 and r.tests[0]["status"] == "wrong"


def test_sandbox_stdout_noise_does_not_break_protocol():
    code = "print('hello')\ndef add(a, b):\n    print('x')\n    return a + b\n"
    assert run(code).all_pass


# ----------------------------------------------------------------------------- extraction
DOC = 'def add(a, b):\n    """Add two numbers.\n\n    Note that this is prose, not code!\n    """\n    return a + b\n'


def test_extract_keeps_docstring_programs_intact():
    # regression: stabilization_loop.validation.extract_code_block truncates at the prose line
    code = extract_program(DOC)
    assert "return a + b" in code and validate_program(code, "add")[0]


def test_extract_fenced_and_think_tags():
    text = "<think>hmm</think>Sure!\n```python\n" + GOOD + "```\nHope it helps"
    assert extract_program(text).strip() == GOOD.strip()
    assert extract_program("```python\n" + GOOD).strip() == GOOD.strip()  # unterminated fence


def test_validate_program_gates():
    assert validate_program("", "add")[1] == "NO_CODE_EXTRACTED"
    assert validate_program("def add(:", "add")[1] == "SYNTAX_ERROR"
    assert validate_program("def sub(a): pass", "add")[1] == "MISSING_SYMBOL"


# ----------------------------------------------------------------------------- anchor
def test_anchor_distance_ignores_names_comments_docstrings():
    a = 'def add(a, b):\n    """doc"""\n    # c\n    return a + b\n'
    b = "def add(x, y):\n    return x + y\n"
    assert ast_distance(a, b) == 0.0


def test_anchor_distance_detects_logic_change():
    a = "def f(xs):\n    return sorted(xs)[0]\n"
    b = "def f(xs):\n    best = None\n    for x in xs:\n        if best is None or x < best:\n            best = x\n    return best\n"
    assert ast_distance(a, b) > 0.3
    assert ast_distance(a, "def f(:") is None


def test_pass_band():
    assert pass_band(0) == "0%" and pass_band(0.4) == "<50%" and pass_band(0.5) == ">=50%"


# ----------------------------------------------------------------------------- analysis maths
def test_ctg_and_mcnemar():
    assert analyze.ctg(np.array([1.0, 1.0, 2.0]), np.array([1.0, 0.0, 1.0])) == 2.0
    assert math.isinf(analyze.ctg(np.array([1.0]), np.array([0.0])))
    assert analyze.mcnemar_exact(np.ones(10), np.zeros(10)) < 0.01
    assert analyze.mcnemar_exact(np.ones(4), np.ones(4)) == 1.0


def _U(solved, cost):
    z = np.zeros(len(solved))
    return {"solved": np.array(solved, float), "cost": np.array(cost, float), "abr": z, "beh": z}


def test_decision_rule():
    n = 20
    # M1 no better than B1 -> STOP
    U = {"M1": _U([1] * 5 + [0] * 15, [1] * n), "B1": _U([1] * 5 + [0] * 15, [1] * n),
         "B2": _U([1] * 10 + [0] * 10, [1] * n), "B3": _U([1] * 12 + [0] * 8, [4] * n)}
    assert analyze.decide(U, 0.25, 0.0)[0] == "STOP"
    # M1 beats B1, >=25% cheaper per solved than B3, pass@1 preserved -> GO
    U["B1"] = _U([1] * 2 + [0] * 18, [0.2] * n)
    U["M1"] = _U([1] * 12 + [0] * 8, [1] * n)
    U["B2"] = _U([1] * 8 + [0] * 12, [0.5] * n)
    assert analyze.decide(U, 0.25, 0.0)[0] == "GO"
    # M1 beats B1 but is worse than B2 and not cheaper enough -> PIVOT
    U["M1"] = _U([1] * 6 + [0] * 14, [1] * n)
    U["B2"] = _U([1] * 10 + [0] * 10, [0.5] * n)
    U["B3"] = _U([1] * 12 + [0] * 8, [1.1] * n)
    assert analyze.decide(U, 0.25, 0.0)[0] == "PIVOT"


def test_tariff_ratio_rescales_strong_only():
    base = {"weak": {"input_per_m": 0.3, "output_per_m": 0.3}, "strong": {"input_per_m": 2.5, "output_per_m": 10.0}}
    t = analyze.Tariff(base, {}, 20)
    assert t.p["strong"]["output_per_m"] == pytest.approx(6.0) and t.p["weak"]["output_per_m"] == 0.3
    assert analyze.Tariff(base, {"strong_output": 1.0}, None).p["strong"]["output_per_m"] == 1.0


# ----------------------------------------------------------------------------- end-to-end (mock)
def test_end_to_end_mock(tmp_path):
    pytest.importorskip("evalplus")
    from hybrid_repair import collect_failures, run_experiment

    out = str(tmp_path)
    try:
        collect_failures.main(["--mock", "--out", out, "--n-failures", "4", "--limit", "25"])
    except Exception as exc:  # no network for the dataset download
        pytest.skip(f"HumanEval+ dataset unavailable: {exc}")
    run_experiment.main(["--mock", "--out", out, "--hint-grid", "50", "--hint-types", "localize"])
    analyze.main(["--out", out, "--boot", "200"])
    rows = [json.loads(x) for x in (tmp_path / "results.jsonl").read_text().splitlines()]
    assert {r["method"] for r in rows} >= {"B1", "B2", "B2eq", "B3", "M1", "M1_localize_50"}
    m1 = next(r for r in rows if r["method"] == "M1")
    assert [u["purpose"] for u in m1["usage"]] == ["review", "repair"]
    assert m1["usage"][0]["out"] <= 75  # hard hint cap respected
    assert (tmp_path / "analysis.md").exists()


def test_find_zero_accepts_any_root():
    """Regression: the semester-1 run counted a correct root of HumanEval/32 as a failure."""
    code = "def find_zero(xs):\n    return -0.6685768983956564\n"
    assert run_inputs(code, "find_zero", [[[-3, 6, 9, -10]]], [0.3763741272657057], 0.0).all_pass
    assert not run_inputs("def find_zero(xs):\n    return 0.5\n", "find_zero", [[[-3, 6, 9, -10]]], [0.3763], 0.0).all_pass
