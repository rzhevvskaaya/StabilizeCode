# LLM Code Generation and Stabilization Pipeline

> Semester-1 system (`stabilization_loop/`, `run.py`). The current project is described in the [root README](../../README.md).

A multi-agent pipeline for automated Python code generation, validation, and repair. The project explores stabilization strategies for detecting generation failures and recovering correct outputs without manual intervention.

## Pipeline Overview

The pipeline consists of specialized agents, each responsible for a distinct stage:

| Component | File | Responsibility |
|---|---|---|
| Supervisor | `supervisor.py` | Profiles the task, estimates complexity (`entropy_est`, `wmax_est`, `es_score`), and assigns a `token_budget`. |
| Context Agent | `context.py` | Optionally reads project files and adds relevant context to the prompt. |
| Base Model | `agents.py` | Generates the initial code. |
| Validation | `validation.py` | Extracts code, checks syntax and required symbols, and runs pytest. |
| AutoCrit | `agents.py` | Repairs code using a digest of test failures. |
| Attenuation | `agents.py` | Activates when `wmax >= 0.85` to break stalled reasoning by changing the temperature or prompt. |
| Oracle | `agents.py` | Makes a final repair attempt after the stabilization cycles are exhausted. |
| Metrics | `metrics.py` | Tracks Entropy, Wmax, ES score, and cycle counters. |

### Escalation Logic (`pipeline.py`)

1. **Supervisor** evaluates the task and sets the execution parameters.
2. **Base Model** generates code, after which tests are run.
3. If validation fails, up to three stabilization cycles are performed: **AutoCrit** in the standard case or **Attenuation** when `wmax >= 0.85`.
4. If the code still fails or the same error recurs after the cycles, **Oracle** is called.
5. All metrics are accumulated in `PipelineMetrics` and saved to the report.

## Project Structure

```text
stabilization_loop/
  config.py           — thresholds, LLM client, .env loading
  supervisor.py       — task assessment
  agents.py           — Base Model, AutoCrit, Attenuation, Oracle
  validation.py       — code extraction and pytest execution
  humaneval_eval.py   — HumanEval evaluation
  reasoning.py        — cleanup of reasoning-model tags
  pipeline.py         — run_pipeline()
  llm.py              — LLM client wrapper
  metrics.py          — pipeline metrics

benchmarks/
  humaneval.py        — HumanEval task loader
  mbpp.jsonl          — MBPP dataset
  tasks.json          — custom task set

tasks/
  registry.py         — four sample tasks for quick checks

experiments/
  analyze_metrics.py  — JSON report analysis

tests/                — pytest tests, one file per task

run.py                — main entry point (HumanEval / benchmark / single task)
run_custom_tasks.py   — run arbitrary tasks from tasks.json
```

## Requirements

- Python 3.10+
- Access to an OpenAI-compatible API (API key and base URL)

## Installation

```bash
python -m venv .venv
.venv\Scripts\activate     # Windows
# source .venv/bin/activate  # Linux / macOS
pip install -r requirements.txt
```

For benchmarks (HumanEval):

```bash
pip install -r requirements-benchmark.txt
```

## Configuration

```bash
copy .env.example .env   # Windows
# cp .env.example .env   # Linux / macOS
```

Edit `.env` and provide your credentials:

```env
LLM_API_KEY=your-api-key
LLM_BASE_URL=https://your-provider-endpoint
LLM_MODEL=your-model-name
```

## Running the Pipeline

**Run one task from the local task set (1–4):**

```bash
python run.py --task 1
```

**Run the full local benchmark:**

```bash
python run.py --benchmark --save-report output/benchmark_report.json
```

**Run HumanEval (first N tasks):**

```bash
python run.py --humaneval --humaneval-limit 10
```

**Run custom tasks from `tasks.json`:**

```bash
python run_custom_tasks.py --tasks benchmarks/tasks.json
python run_custom_tasks.py --tasks benchmarks/tasks.json --task-id T001
python run_custom_tasks.py --tasks benchmarks/tasks.json --save-report output/report.json
```

## Key Parameters (`config.py`)

| Parameter | Default | Description |
|---|---:|---|
| `WMAX_THRESHOLD` | `0.85` | Threshold for switching from AutoCrit to Attenuation. |
| `MAX_STAB_CYCLES` | `3` | Maximum number of stabilization cycles. |
| `MIN_TOKEN_BUDGET` | `512` | Minimum token budget. |
| `REASONING_MODEL_MIN_TOKEN_BUDGET` | `2048` | Minimum budget for reasoning models to prevent truncation. |
| `ES_STAB_TRIGGER` | `0.45` | ES threshold for starting stabilization. It is configured, but escalation is currently determined by test results. |
| `ES_ORACLE_TRIGGER` | `0.75` | ES threshold for calling Oracle. |

## Programmatic Usage

```python
from stabilization_loop import run_pipeline
from tasks.registry import TASK_REGISTRY

result = run_pipeline(task_spec=TASK_REGISTRY[1])
print(result["success"], result["metrics"].summary())
```

## Analyzing Results

```bash
python experiments/analyze_metrics.py output/benchmark_report.json
```

## `hybrid_repair` Experiment

For a comparison of Strong Reviewer → Cheap Repair, Direct Strong Repair, and Blind Resampling, see [HUMANEVAL_PILOT.md](HUMANEVAL_PILOT.md).
