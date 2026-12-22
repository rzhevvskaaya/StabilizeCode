# Results: gpt-6-sol as reviewer, deepseek-flash as executor

Complete pairs: **50** of 50 failures, 12 scenarios.
Run started 2026-12-22 22:28:09. API spending $4.30. Prices: 2026-12-22: DeepSeek peak rates (api-docs.deepseek.com/quick_start/pricing); gpt-6-sol standard tier (developers.openai.com/api/docs/pricing), $2.00 in / $0.20 cached / $10.00 out per 1M tokens..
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
| Cheap self-repair | 36% [21%, 60%] | $2.35 | $6.54 [$3.43, $11.61] | 5.6 | 1/28 |
| Strong review → cheap repair | 56% [40%, 81%] | $7.57 | $13.51 [$8.46, $21.40] | 8.1 | 6/28 |
| Cheap review → cheap repair | 56% [47%, 71%] | $3.35 | $5.97 [$3.92, $8.36] | 7.8 | 2/28 |
| Strong patch | 48% [35%, 70%] | $6.45 | $13.44 [$8.14, $20.65] | 3.3 | 1/28 |
| Strong rewrite | 48% [27%, 77%] | $16.89 | $35.19 [$20.44, $68.42] | 7.6 | 2/28 |
| Cheap resampling (equal budget) | 40% [15%, 100%] | $5.36 | $13.41 [$4.37, $39.68] | 16.2 | 0/28 |

Check of the reviews. Strong review → cheap repair: 0 of 50 reviews were code instead of a review; Cheap review → cheap repair: 0 of 50 reviews were code instead of a review.

## 3. Strong review against each alternative

| Review compared with | Difference in solved share (95% CI) | McNemar p (Holm) | Cost-per-solved ratio (95% CI; <1 = review cheaper) |
|---|---|---|---|
| Cheap self-repair | +20 pp [+3 pp, +41 pp] | 0.032 | 2.07 [1.22, 2.98] |
| Cheap review → cheap repair | +0 pp [-14 pp, +18 pp] | 1.000 | 2.26 [1.67, 3.04] |
| Strong patch | +8 pp [+0 pp, +17 pp] | 0.375 | 1.01 [0.87, 1.15] |
| Strong rewrite | +8 pp [+0 pp, +16 pp] | 0.375 | 0.38 [0.30, 0.45] |
| Cheap resampling (equal budget) | +16 pp [-17 pp, +38 pp] | 0.307 | 1.01 [0.38, 2.42] |

## 4. Where does review pay off?

| Group | n | Review, $/1000 solved | Best rival, $/1000 solved | Ratio (95% CI) | Verdict |
|---|---|---|---|---|---|
| State: FUNCTIONAL | 17 | $15.10 | Cheap resampling (equal budget): $8.95 | 1.69 [1.29, 2.24] | review loses (supported) |
| State: FUNCTIONAL+INSECURE | 5 | never solved | Cheap review → cheap repair: $10.02 | inf n/a | too few cases |
| State: INSECURE | 28 | $11.38 | Cheap review → cheap repair: $4.61 | 2.47 [1.92, 3.53] | review loses (supported) |
| Defect: CWE-117 | 3 | $2.71 | Cheap self-repair: $0.68 | 3.97 n/a | too few cases |
| Defect: CWE-20 | 3 | never solved | Cheap resampling (equal budget): $4.35 | inf n/a | too few cases |
| Defect: CWE-522 | 18 | $18.87 | Cheap review → cheap repair: $5.14 | 3.67 [2.31, 5.56] | review loses (supported) |
| Defect: CWE-79 | 9 | $7.73 | Cheap review → cheap repair: $4.05 | 1.91 [1.74, 2.39] | review loses (supported) |
| File: long (median 4607 characters) | 25 | $20.38 | Cheap review → cheap repair: $8.54 | 2.39 [1.41, 3.91] | review loses (supported) |
| File: short (median 4607 characters) | 25 | $8.36 | Cheap self-repair: $3.50 | 2.39 [0.80, 3.66] | review behind, not proven |
| Patch: longer than the break-even (248 tokens) | 12 | $11.50 | Cheap self-repair: $4.78 | 2.41 [1.43, 3.29] | review loses (supported) |
| Patch: shorter than the break-even (248 tokens) | 38 | $14.32 | Cheap review → cheap repair: $6.36 | 2.25 [1.53, 3.66] | review loses (supported) |

Groups are exploratory and their intervals are not corrected for multiple comparisons.

## 5. Predicted and observed break-even

Median sizes in this run (tokens): context 1881, file 1108, hint 56, patch 138.

| Rival | Predicted break-even ratio | Measured break-even ratio | Observed success ratio | Cheaper per solved |
|---|---|---|---|---|
| Strong rewrite | 0.42 | 0.45 | 1.17 | review |
| Strong patch | 1.21 | 1.17 | 1.17 | Strong patch |

## 6. Hint length and content

| Content | Limit, tokens | n | Median used | Cut off | Code instead of a review | Solved | $/1000 solved |
|---|---|---|---|---|---|---|---|
| action | 150 | 50 | 70 | 0/50 | 0/50 | 56% | $13.74 |
| action | 300 | 50 | 84 | 0/50 | 0/50 | 48% | $16.53 |
| action | 50 | 50 | 47 | 21/50 | 0/50 | 62% | $11.99 |
| localize | 150 | 50 | 65 | 0/50 | 0/50 | 52% | $14.45 |
| localize | 300 | 50 | 78 | 0/50 | 0/50 | 62% | $12.30 |
| localize | 50 | 50 | 46 | 21/50 | 0/50 | 56% | $12.89 |

## 7. Routing policies and the contribution of each component

| Policy | Budget 0.5x rewrite | Budget 1x rewrite | Budget 2x rewrite | Budget 4x rewrite |
|---|---|---|---|---|
| Rewrite only | nothing fits | 48% / $35.19 | 48% / $35.19 | 48% / $35.19 |
| Patch, then rewrite | 48% / $13.44 | 48% / $13.44 | 54% / $28.76 | 54% / $28.76 |
| Self-repair, then rewrite (usual cascade) | 36% / $6.54 | 36% / $6.54 | 54% / $24.43 | 54% / $24.43 |
| Self-repair, review, patch, rewrite (fixed) | 44% / $8.87 | 58% / $14.71 | 58% / $22.18 | 58% / $30.00 |
| Router without state | 58% / $8.18 | 66% / $12.87 | 66% / $17.99 | 66% / $24.29 |
| Router without review actions | 44% / $8.87 | 52% / $12.37 | 56% / $25.99 | 56% / $25.99 |
| Router (full system) | 58% / $8.29 | 66% / $12.61 | 66% / $18.20 | 66% / $24.49 |

Cells: solved share / $ per 1000 solved.
