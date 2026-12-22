# Architecture

```mermaid
flowchart LR
  T[BaxBench task] --> G[Generator<br/>cheap]
  G --> V{Verifier<br/>tests + exploits}
  V -- green --> D[Deliver]
  V -- failed: state, report --> R{Router<br/>max p/c within budget}
  R --> S[Self-repair<br/>cheap]
  R --> W[Reviewer, strong<br/>≤75 tokens] --> C[Repairer<br/>cheap]
  R --> P[Patcher<br/>strong]
  R --> F[Rewriter<br/>strong]
  S & C & P & F --> V2{Verifier}
  V2 -- green --> D
  V2 -- failed --> R
  R -- nothing fits --> B[Deliver the best candidate]
```

| File | Responsibility |
|---|---|
| `bench.py` | loads BaxBench scenarios without the Docker SDK |
| `runtime.py`, `_launcher.py` | fresh process, directory and port for every test |
| `verifier.py` | verdict, failure state, report for the models |
| `llm.py` | DeepSeek and OpenAI-compatible (Qwen proxy) requests, token cost, cache, spending limit |
| `agents.py` | prompts and output formats |
| `actions.py` | the repair actions that are compared |
| `router.py`, `orchestrator.py` | choice of action, budgeted loop |
| `experiment.py`, `analysis.py`, `stats.py` | paired experiment, tables, statistics |
| `economics.py`, `figures.py` | break-even model, figures |

## Key decisions

1. **Every repair starts from the same failed file**, not from the previous repair. Actions are then comparable pair by pair,
   and any routing policy can be replayed exactly from recorded outcomes without new API calls.
2. **Router rule: highest success probability per dollar first.** For options tried until the first success this order
   minimizes expected cost when outcomes are independent. Probabilities are estimated per failure state and shrunk towards
   the overall rate, because some states are rare. In evaluation, the router never sees the scenario it is tested on.
3. **Hidden reasoning is switched off for the reviewer.** Reasoning tokens are billed as output. 500 of them make a 150-token
   review 1.25x as expensive as a complete rewrite without reasoning.
4. **The strong patch is a baseline.** It also avoids writing the whole file with the strong model, so it is the most
   serious competitor of review.
5. **No Docker.** BaxBench needs Docker for isolation and for a few file operations. We keep its tests unchanged and replace
   only those helpers. The other 13 scenarios touch the container's file system, run shell or code payloads, or need extra packages, so they are excluded.
6. **Costs use list prices without cache discounts**, otherwise the action that runs second would look cheaper. The
   discounted amount is recorded too (`usd_billed`). DeepSeek is priced at the peak rate, which is unfavourable for review.
7. **Plain HTTP instead of an SDK**: the providers need different parameters, and the tests can use a local server.
