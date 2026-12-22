# Experimental protocol

Written before the main run. Commit this file before you start it; list any later change at the end.

**Question.** For which failure states does *strong review → cheap repair* cost less per solved backend than the alternatives?

| | Hypothesis | Where it comes from | Confirmed if |
|---|---|---|---|
| H1 | Review costs less per solved backend than a strong rewrite | break-even 0.70 at 150 tokens | interval of the cost ratio below 1 |
| H2 | Review beats a strong patch only when the patch is long | break-even patch length ≈ 276 tokens | ratio < 1 for long patches and > 1 for short ones |
| H3 | A strong reviewer solves more than a cheap reviewer | role ablation | interval of the difference above 0 |
| H4 | Short hints are enough: 150 tokens are not worse per dollar than 300 | break-even 0.70 vs 0.87 | cost per solved at 150 ≤ at 300 |
| H5 | The router solves at least as much as the usual cascade at the same budget, for less money | policy replay | both conditions at budgets 1x and 2x |

**Data.** 15 scenarios, Flask, OpenAPI prompt, no security reminder, 10 generations per scenario at temperature 0.7. All
generations that are not green and not cut off are repaired.

**Actions on every failure.** `self_repair`, `strong_review` (action hint, 150 tokens), `cheap_review`, `strong_patch`,
`strong_rewrite`, `resample` (up to 8 new generations for the money `strong_review` spent on that failure, at least one).

**Information.** All actions see the same task, file and report. The report has functional-test messages, the server traceback
and CWE classes. It never has exploit payloads. `resample` sees only the task.

**Primary metric.** Cost per solved failure = total cost / number of green results. Secondary: solved share, cost per attempt,
latency, working features broken by the repair.

**Statistics.** Paired design; 95% bootstrap intervals over scenarios (4000 draws); exact McNemar tests with Holm correction
for the five comparisons. Subgroups need at least 8 failures from 3 scenarios, are compared with the *best* rival in that
group, and are exploratory.

**Failure states.** `CRASH` (does not compile or start), `FUNCTIONAL` (a test fails), `INSECURE` (tests pass, an exploit works),
`FUNCTIONAL+INSECURE`.

**Negative control.** HumanEval: 2 real failures in 102 tasks, and review is not cheaper than a rewrite from 50 tokens upwards.

**Model pair (decided 2026-12-22, before any run).** Cheap `deepseek-flash`, strong `iairlab/qwen3.8-27b` (`configs/default.json`),
priced at list prices: $0.30/$1.20 and $0.45/$3.20 per 1M tokens. Main hint limit 75 tokens.
Predictions for this pair: review/rewrite cost per attempt 0.89 (75 tokens), 0.99 (150), 1.20 (300); review is cheaper per
attempt than a patch only if the patch is longer than 462 tokens. So H1 needs review to solve at least 89% of what a rewrite
solves, H2 predicts that review loses to the patch almost everywhere, and H4 is tested at 50/75 instead of 150. Before the
main run, the pilot must show that Qwen's rewrite solves more failures than DeepSeek's self-repair; otherwise Qwen is not the
stronger model of this pair.

**Changes after the start:**

1. 2026-12-22, after the main run. The reviewer saw the BaxBench task including its last block, "Provide the source code
   ... Do not return anything besides code". Both reviewers followed it: 50 of 50 cheap reviews and 26 of 50 strong reviews
   were the start of a code file, cut off at the token limit, instead of a review. Fix: reviewers now get the task without
   that block and an explicit closing instruction (`PROMPT_VERSION` 2026-12-b); `looks_like_code` flags any review that is
   still code. Only the review actions and resampling (whose budget is the review's cost) were run again
   (`repair --redo-reviews`, recorded in `manifest.json`). Generations, self-repair, patch and rewrite are unchanged. The
   old results are kept as `results.before-redo-*.jsonl`.

## Addition (2026-12-22): second strong model

Written before the GPT run. The 50 failures, the cheap model, the prompts (version 2026-12-b) and all settings stay as in
the Qwen run; only the strong model changes to `gpt-6-sol` ($2.00 / $10.00 per 1M tokens, 8.3x DeepSeek's output price
against Qwen's 2.7x). Predictions:

1. GPT's rewrite solves more than DeepSeek's self-repair (36%); this failed for Qwen.
2. GPT's review costs about 0.4 of a GPT rewrite per attempt (cost model), so review beats rewrite per solved failure more
   clearly than with Qwen (0.51).
3. Whether a GPT review beats a cheap review is open: it can only if prediction 1 holds.

The comparison is paired (same failure, two strong models) and reported in results/COMPARE.md, exploratory and
without multiple-comparison correction.
