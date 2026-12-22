# Comparison of strong models on the same failures

Runs: `results\main` (iairlab/qwen3.8-27b), `results\gpt` (gpt-6-sol).
Cheap model in all runs: `deepseek-flash`. Failures compared: **50** from 12 scenarios,
the same backends in every run. Each run is priced with its own list prices. Intervals: bootstrap over scenarios.

## 1. All actions

| Action | iairlab/qwen3.8-27b: solved / $ per 1000 solved | gpt-6-sol: solved / $ per 1000 solved |
|---|---|---|
| Cheap self-repair | 36% / $6.54 | 36% / $6.54 |
| Strong review → cheap repair | 44% / $8.41 | 56% / $13.51 |
| Cheap review → cheap repair | 56% / $5.97 | 56% / $5.97 |
| Strong patch | 26% / $12.61 | 48% / $13.44 |
| Strong rewrite | 34% / $16.63 | 48% / $35.19 |
| Cheap resampling (equal budget) | 24% / $10.95 | 40% / $13.41 |

## 2. The project's questions for each strong model

| Strong model | Output price vs cheap | Review / rewrite, cost per attempt | Review / rewrite, cost per solved (95% CI) | Is it stronger? Rewrite minus self-repair, solved | Does a strong reviewer help? Strong minus cheap review, solved |
|---|---|---|---|---|---|
| iairlab/qwen3.8-27b | 2.7x | 0.65 | 0.51 [0.30, 0.65] | -2 pp [-24 pp, +26 pp] | -12 pp [-29 pp, +9 pp] |
| gpt-6-sol | 8.3x | 0.45 | 0.38 [0.30, 0.45] | +12 pp [-10 pp, +38 pp] | +0 pp [-14 pp, +19 pp] |

Below 1 in the cost columns means review is cheaper. "Is it stronger?" above 0 means the strong model repairs better than the
cheap one; only then can a strong reviewer be expected to beat a cheap reviewer.

## 3. Strong models against each other, failure by failure

| Comparison | Difference in solved share (95% CI) | McNemar p | Cost-per-solved ratio (95% CI) |
|---|---|---|---|
| Strong review → cheap repair: gpt-6-sol vs iairlab/qwen3.8-27b | +12 pp [+0 pp, +21 pp] | 0.031 | 1.61 [1.18, 2.03] |
| Strong patch: gpt-6-sol vs iairlab/qwen3.8-27b | +22 pp [+11 pp, +30 pp] | 0.003 | 1.07 [0.52, 2.06] |
| Strong rewrite: gpt-6-sol vs iairlab/qwen3.8-27b | +14 pp [+2 pp, +36 pp] | 0.039 | 2.12 [1.17, 2.87] |

Ratios below 1 mean the first named model is cheaper per solved failure. Exploratory: not corrected for multiple comparisons.
