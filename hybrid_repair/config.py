"""Configuration for the Strong-Reviewer vs. Direct-Repair vs. Blind-Resampling experiment.

Two *independent* model endpoints are used (weak/cheap and strong/expensive), each with its own
base URL, key, model name and price list. Everything is overridable via environment variables
(``.env`` is read the same way as in ``stabilization_loop.config``) or CLI flags.

PRICES ARE PLACEHOLDERS. Check the current tariff of your providers before reporting any $ figure.
The raw token counts are always logged, so ``analyze.py`` can recompute every cost under any tariff
(see ``--price-ratios``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
try:  # optional
    from dotenv import load_dotenv

    load_dotenv(_ROOT / ".env")
except ImportError:  # pragma: no cover
    pass


@dataclass
class Pricing:
    """USD per 1M tokens."""

    input_per_m: float
    output_per_m: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_m + output_tokens * self.output_per_m) / 1_000_000


@dataclass
class ModelSpec:
    role: str  # "weak" | "strong"
    model: str
    base_url: str
    api_key: str
    pricing: Pricing

    @property
    def is_mock(self) -> bool:
        return self.base_url.startswith("mock")


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def load_model_specs(mock: bool = False) -> tuple[ModelSpec, ModelSpec]:
    """Read WEAK_* / STRONG_* settings. Falls back to LLM_* from the original pipeline."""
    if mock:
        return (
            ModelSpec("weak", "mock-weak-7b", "mock://weak", "-", Pricing(0.30, 0.30)),
            ModelSpec("strong", "mock-strong-4o", "mock://strong", "-", Pricing(2.50, 10.00)),
        )

    default_url = os.getenv("LLM_BASE_URL", "")
    default_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    weak = ModelSpec(
        role="weak",
        model=os.getenv("WEAK_MODEL", "Qwen/Qwen2.5-7B-Instruct"),
        base_url=os.getenv("WEAK_BASE_URL", default_url),
        api_key=os.getenv("WEAK_API_KEY", default_key),
        pricing=Pricing(_f("WEAK_PRICE_IN", 0.30), _f("WEAK_PRICE_OUT", 0.30)),
    )
    strong = ModelSpec(
        role="strong",
        model=os.getenv("STRONG_MODEL", "gpt-4o"),
        base_url=os.getenv("STRONG_BASE_URL", "https://api.openai.com/v1"),
        api_key=os.getenv("STRONG_API_KEY", default_key),
        pricing=Pricing(_f("STRONG_PRICE_IN", 2.50), _f("STRONG_PRICE_OUT", 10.00)),
    )
    return weak, strong


@dataclass
class ExperimentConfig:
    # --- data ---------------------------------------------------------------------------------
    dataset: str = "humaneval_plus"
    n_dev_tests: int = 5  # first n base inputs are "public" dev tests shown to the models
    max_digest_tests: int = 3  # failing dev tests shown in the feedback digest
    max_repr_chars: int = 200

    # --- failure collection ---------------------------------------------------------------------
    gen_temperature: float = 0.0  # initial weak generation (deterministic => fixed failure set)
    n_failures: int = 50
    gen_max_tokens: int = 768

    # --- repair stage ---------------------------------------------------------------------------
    weak_temperature: float = 0.7  # ONE temperature for every weak call after the first failure,
    # so B1/B2/M1 differ only in *what the weak model sees*, not in sampling noise.
    strong_temperature: float = 0.0
    repair_max_tokens: int = 768
    strong_repair_max_tokens: int = 1024
    hint_tokens: int = 75  # reviewer hard cap (pilot passport: 75)
    hint_type: str = "localize"  # "localize" | "action"
    repair_sees_feedback: bool = True  # M1 weak repairer also sees the same test digest as B1
    b2_k: int = 3  # fixed-k blind resampling (pilot passport)
    b2_eq_max_k: int = 30  # safety cap for the cost-matched variant
    seeds: int = 1

    # --- execution sandbox ----------------------------------------------------------------------
    per_test_timeout_s: float = 3.0
    total_timeout_s: float = 120.0
    mem_limit_mb: int = 1024

    # --- anchor break -------------------------------------------------------------------------
    anchor_tau: float = 0.30  # normalised-AST distance >= tau  =>  "logic changed"

    # --- io -------------------------------------------------------------------------------------
    out_dir: Path = field(default_factory=lambda: _ROOT / "output" / "hybrid")
    cache_path: Path | None = None
    mock: bool = False

    def __post_init__(self) -> None:
        self.out_dir = Path(self.out_dir)
        if self.cache_path is None:
            self.cache_path = self.out_dir / "llm_cache.jsonl"
