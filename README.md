# Stabilizing code generation through review by a strong model under a limited budget

A cheap LLM writes a backend. It does not work, or it can be hacked. Who should fix it?

* the cheap model alone,
* the strong model (full rewrite or a small patch),
* or **both**: the strong model writes a short review, the cheap model rewrites the file.

This repository measures **in which failure states the third option costs least per solved backend**, and contains a
multi-agent system that picks the repair action under a budget.

| | |
|---|---|
| Tasks | 15 scenarios of [BaxBench](https://baxbench.com) (ICML 2025), official tests and exploits, Flask |
| Success | all functional tests pass **and** no exploit succeeds |
| Models | cheap `deepseek-flash`, strong `iairlab/qwen3.8-27b` via the university proxy (`configs/default.json`) |
| Compared | self-repair, equal-budget resampling, strong patch, strong rewrite, cheap review, strong review |
| Docker | not needed |

## Status of the results

| Result | Status |
|---|---|
| Break-even analysis (real prices, measured file sizes) | done: `python -m backend_repair economics` |
| Validation of the Docker-free runtime (15 secure backends, 27 seeded bugs) | done: `python -m pytest` |
| Paired experiment with real models | **run it with the commands below**; output goes to `results/main/REPORT.md` |

## Install

Python 3.12 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # Linux / macOS
pip install -r requirements.txt
python -m pytest                  # about 1.5 minutes, no API calls
copy .env.example .env            # then put DEEPSEEK_API_KEY and QWEN_API_KEY into .env
```

## Reproduce the experiment

```bash
python -m backend_repair check                         # keys, model names, runtime (under $0.01)

# Pilot: 30 backends, all repair actions (roughly $1)
python -m backend_repair collect --samples 2 --out results/pilot
python -m backend_repair repair  --out results/pilot --max-usd 2
python -m backend_repair analyze --out results/pilot

# Main run: 150 backends, all repair actions and the hint grid (see the cost note)
python -m backend_repair collect --samples 10
python -m backend_repair repair --hint-grid --max-usd 15
python -m backend_repair analyze                       # results/main/REPORT.md + figures + router.json

# Only if the run was made with version 1.1.0 or older (reviews were code): re-run the review actions
python -m backend_repair repair --hint-grid --redo-reviews --max-usd 5
```

*Cost.* At the configured prices one failure costs about $0.012 for the six main actions and $0.016 more for the hint grid,
estimated for files as short as our reference solutions; model-written files are usually longer, so plan for up to twice
that. `--max-usd` is a hard stop per command. Every answer is cached, so an interrupted command continues where it
stopped when you run it again.

*Price ratio.* Qwen's output costs only 2.7 times DeepSeek's, so a review saves little against a Qwen rewrite
(`python -m backend_repair economics`). The hint limit is 75 tokens for that reason.

Run the complete system on one task:

```bash
python -m backend_repair solve --scenario Login --budget 0.03 --save app.py
```

> **Security.** Generated code runs on your computer with your user rights. Keys are removed from its environment and
> each test uses a temporary directory, but this is not a sandbox. Use a virtual machine for long unattended runs.

Try everything without keys: add `--config configs/mock.json --out results/mock`. Those numbers are invented and marked.

## Second strong model: GPT on the same failures

Qwen is the default strong model. To check whether the results depend on it, the same 50 failed backends are repaired a
second time with `gpt-6-sol` (configs/openai.json; the cheap model and all settings are identical):

```
python -m backend_repair check   --config configs/openai.json
python -m backend_repair repair  --config configs/openai.json --out results/gpt --from results/main --hint-grid
python -m backend_repair analyze --config configs/openai.json --out results/gpt
python -m backend_repair compare results/main results/gpt
```

`--from` copies the generated backends and the answer cache of the Qwen run, so the failures are the same file for file
and the DeepSeek-only actions replay the recorded answers at no cost. `compare` writes results/COMPARE.md: every action
for both models, the project's questions per model (is the strong model stronger than the cheap one, does a strong review
beat a cheap one, review vs rewrite), and paired tests of GPT against Qwen. Estimated API cost: about $4-6.

## Repository

```
backend_repair/      the system: agents, actions, router, orchestrator, runtime, verifier, statistics, economics
configs/             models, prices and experiment settings
vendor/baxbench/     unmodified BaxBench tests (MIT licence, pinned commit)
tests/               unit tests, 15 secure reference backends, 27 seeded bugs
results/             semester-1 data, BaxBench leaderboard snapshot; your runs appear here
docs/                ARCHITECTURE.md, PROTOCOL.md, figures
hybrid_repair/, stabilization_loop/, run.py    semester-1 code (docs/semester1), kept as the HumanEval control
```

## Limitations

* Flask only (FastAPI has launcher support, but is not validated); 15 of 28 scenarios; one pair of models per run.
* "Secure" means that no BaxBench exploit succeeded. Four SQL injections that we planted are **not** detected by those
  exploits (`tests/test_runtime_validation.py`).
* The verifier tells models which CWE class was exploited (never the payload). This assumes a security scanner; set
  `reveal_cwe: false` to study the case without one.
* Prices change. They are stored in `configs/` with the date they were read.

BaxBench: Vero et al., ICML 2025, [arXiv:2502.11844](https://arxiv.org/abs/2502.11844).
