# Semester 1: HumanEval+ run (kept as a negative control)

`llm_cache.jsonl` holds 164 real API answers from **two different models**:

| Model | Tasks | Recorded failures |
|---|---|---|
| `deepseek-reasoner` | 102 (HumanEval/0-101) | 3 |
| `iairlab/gpt-oss-120b` | 62 | 0 |

`failures.jsonl` holds the 3 failures. One of them, HumanEval/32 (`find_zero`), is **not a model error**: the model returned
-0.66858, a valid root of the polynomial, but the old checker accepted one specific root only. The checker is fixed
(`hybrid_repair/_sandbox_runner.py`, regression test in `tests/test_hybrid_repair.py`). Real failures: 2 of 102.

The old `output/dry` results were produced by scripted mock models, not by LLMs, and were removed.
