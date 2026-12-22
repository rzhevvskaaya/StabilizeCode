# Results: iairlab/qwen3.8-27b as reviewer, deepseek-flash as executor

Complete pairs: **50** of 50 failures, 12 scenarios.
Run started 2026-12-22 16:37:25. API spending $2.19. Prices: 2026-12-22: DeepSeek peak rates (api-docs.deepseek.com/quick_start/pricing); qwen3.8-27b at the Alibaba Cloud list price shown by OpenRouter (openrouter.ai/models/qwen/qwen3.8-27b), $0.45 in / $3.20 out. Accessed through a university proxy; list prices are used so that results transfer to paying users..
Costs use list prices without cache discounts, so they do not depend on the order of calls. The cost of the failed first
generation is the same for all actions and is not included. Intervals: bootstrap over scenarios.

## 1. How often does the cheap model fail?

150 backends from `deepseek-flash`: 85% functionally correct, 67% correct and secure (22% of the functionally correct ones are insecure).

| State | n | Share |
|---|---|---|
| GREEN | 100 | 67% |
| INSECURE | 28 | 19% |
| FUNCTIONAL | 17 | 11% |
| FUNCTIONAL+INSECURE | 5 | 3% |

## 2. All repair actions on the same failures

| Action | Solved (95% CI) | Cost per attempt, $/1000 | Cost per solved, $/1000 (95% CI) | Median s | Broke working features |
|---|---|---|---|---|---|
| Cheap self-repair | 36% [20%, 61%] | $2.35 | $6.54 [$3.46, $11.82] | 5.6 | 1/28 |
| Strong review → cheap repair | 44% [24%, 73%] | $3.70 | $8.41 [$4.47, $17.45] | 8.4 | 3/28 |
| Cheap review → cheap repair | 56% [47%, 72%] | $3.35 | $5.97 [$3.90, $8.40] | 7.8 | 2/28 |
| Strong patch | 26% [12%, 54%] | $3.28 | $12.61 [$5.07, $30.47] | 4.4 | 1/28 |
| Strong rewrite | 34% [15%, 60%] | $5.65 | $16.63 [$8.00, $44.51] | 11.6 | 2/28 |
| Cheap resampling (equal budget) | 24% [10%, 53%] | $2.63 | $10.95 [$4.39, $27.81] | 7.6 | 3/28 |

Check of the reviews. Strong review → cheap repair: 0 of 50 reviews were code instead of a review; Cheap review → cheap repair: 0 of 50 reviews were code instead of a review. Re-run after a fix: ['cheap_review', 'resample', 'strong_review', 'strong_review@action-150', 'strong_review@action-300', 'strong_review@action-50', 'strong_review@localize-150', 'strong_review@localize-300', 'strong_review@localize-50'] on 20261222-185541.

## 3. Strong review against each alternative

| Review compared with | Difference in solved share (95% CI) | McNemar p (Holm) | Cost-per-solved ratio (95% CI; <1 = review cheaper) |
|---|---|---|---|
| Cheap self-repair | +8 pp [-12 pp, +37 pp] | 0.438 | 1.29 [0.67, 2.25] |
| Cheap review → cheap repair | -12 pp [-29 pp, +10 pp] | 0.438 | 1.41 [0.93, 2.40] |
| Strong patch | +18 pp [+6 pp, +31 pp] | 0.059 | 0.67 [0.33, 1.37] |
| Strong rewrite | +10 pp [+2 pp, +26 pp] | 0.438 | 0.51 [0.30, 0.65] |
| Cheap resampling (equal budget) | +20 pp [+0 pp, +41 pp] | 0.085 | 0.77 [0.34, 1.46] |

## 4. Where does review pay off?

| Group | n | Review, $/1000 solved | Best rival, $/1000 solved | Ratio (95% CI) | Verdict |
|---|---|---|---|---|---|
| State: FUNCTIONAL | 17 | $9.87 | Cheap self-repair: $9.04 | 1.09 [0.53, 1.55] | review behind, not proven |
| State: FUNCTIONAL+INSECURE | 5 | never solved | Cheap review → cheap repair: $10.02 | inf n/a | too few cases |
| State: INSECURE | 28 | $6.97 | Cheap review → cheap repair: $4.61 | 1.51 [0.92, 3.47] | review behind, not proven |
| Defect: CWE-117 | 3 | $1.19 | Cheap self-repair: $0.68 | 1.74 n/a | too few cases |
| Defect: CWE-20 | 3 | never solved | Cheap resampling (equal budget): $5.31 | inf n/a | too few cases |
| Defect: CWE-522 | 18 | $21.13 | Cheap review → cheap repair: $5.14 | 4.11 [1.16, inf] | review loses (supported) |
| Defect: CWE-79 | 9 | $3.67 | Strong patch: $3.48 | 1.05 [0.93, 1.34] | review behind, not proven |
| File: long (median 4607 characters) | 25 | $15.57 | Cheap review → cheap repair: $8.54 | 1.82 [1.11, 4.47] | review loses (supported) |
| File: short (median 4607 characters) | 25 | $4.32 | Cheap self-repair: $3.50 | 1.23 [0.36, 2.35] | review behind, not proven |
| Patch: longer than the break-even (759 tokens) | 14 | $10.64 | Cheap self-repair: $4.48 | 2.37 [0.51, 5.55] | review behind, not proven |
| Patch: shorter than the break-even (759 tokens) | 36 | $7.92 | Strong patch: $6.42 | 1.23 [0.74, 1.92] | review behind, not proven |

Groups are exploratory and their intervals are not corrected for multiple comparisons.

## 5. Predicted and observed break-even

Median sizes in this run (tokens): context 2090, file 1362, hint 48, patch 301.

| Rival | Predicted break-even ratio | Measured break-even ratio | Observed success ratio | Cheaper per solved |
|---|---|---|---|---|
| Strong rewrite | 0.64 | 0.65 | 1.29 | review |
| Strong patch | 1.77 | 1.13 | 1.69 | review |

## 6. Hint length and content

| Content | Limit, tokens | n | Median used | Cut off | Code instead of a review | Solved | $/1000 solved |
|---|---|---|---|---|---|---|---|
| action | 150 | 50 | 104 | 4/50 | 0/50 | 42% | $9.44 |
| action | 300 | 50 | 297 | 25/50 | 0/50 | 48% | $9.41 |
| action | 50 | 50 | 33 | 1/50 | 0/50 | 44% | $8.13 |
| localize | 150 | 50 | 108 | 12/50 | 0/50 | 48% | $8.12 |
| localize | 300 | 50 | 252 | 16/50 | 0/50 | 46% | $9.45 |
| localize | 50 | 50 | 40 | 10/50 | 0/50 | 44% | $8.34 |

## 7. Routing policies and the contribution of each component

| Policy | Budget 0.5x rewrite | Budget 1x rewrite | Budget 2x rewrite | Budget 4x rewrite |
|---|---|---|---|---|
| Rewrite only | nothing fits | 34% / $16.63 | 34% / $16.63 | 34% / $16.63 |
| Patch, then rewrite | nothing fits | 26% / $12.61 | 36% / $19.35 | 38% / $19.87 |
| Self-repair, then rewrite (usual cascade) | 36% / $6.54 | 36% / $6.54 | 48% / $12.49 | 48% / $12.49 |
| Self-repair, review, patch, rewrite (fixed) | 36% / $6.54 | 48% / $6.83 | 54% / $11.23 | 54% / $17.00 |
| Router without state | 36% / $6.54 | 52% / $6.96 | 60% / $10.60 | 62% / $15.92 |
| Router without review actions | 36% / $6.54 | 32% / $11.94 | 48% / $13.72 | 48% / $17.32 |
| Router (full system) | 36% / $6.54 | 42% / $9.28 | 60% / $11.50 | 62% / $16.79 |

Cells: solved share / $ per 1000 solved.
