"""Experiment settings: ``configs/*.json`` + keys from ``.env``."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from backend_repair.llm import CallCache, ChatClient, ModelConfig, Price, SpendingLimit

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Minimal .env reader. A non-empty value in .env wins over a variable set elsewhere (e.g. with setx on Windows).

    Handles what Windows editors produce: a byte-order mark, ``export`` prefixes and comments after the value.
    """
    if not path.exists():
        if (path.parent / ".env.txt").exists():
            raise SystemExit("Found .env.txt but no .env: rename the file to exactly .env (Windows hides the .txt ending).")
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.strip().partition("=")
        name = name.strip().removeprefix("export ").strip()
        if not sep or not name or name.startswith("#"):
            continue
        value = value.strip()
        if value[:1] in "'\"" and value[:1] and value.count(value[0]) >= 2:
            value = value[1:value.index(value[0], 1)]
        else:
            value = value.split(" #")[0].split("\t#")[0].strip()
        if value:
            os.environ[name] = value


@dataclass
class Settings:
    cheap: ModelConfig
    strong: ModelConfig
    framework: str = "Flask"
    safety_prompt: str = "none"  # BaxBench: none | generic | specific
    reveal_cwe: bool = True
    cheap_temperature: float = 0.7
    strong_temperature: float = 0.0
    max_code_tokens: int = 8000
    max_review_reasoning: int = 4000  # head-room for hidden reasoning, only if reasoning is enabled
    hint_tokens: int = 150
    hint_type: str = "action"
    resample_max: int = 8
    test_timeout_s: float = 60.0
    prices_checked: str = ""
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, path: str | Path) -> "Settings":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_dict(cls, raw: dict) -> "Settings":
        models = {}
        for role in ("cheap", "strong"):
            spec = dict(raw["models"][role])
            models[role] = ModelConfig(role=role, price=Price(**spec.pop("price")), **spec)
        return cls(**models, **raw.get("experiment", {}), prices_checked=raw.get("prices_checked", ""), raw=raw)

    @property
    def is_mock(self) -> bool:
        return "mock" in (self.cheap.provider, self.strong.provider)

    def clients(self, cache_path: Path | None, max_usd: float, backend=None) -> tuple[ChatClient, ChatClient]:
        if self.is_mock and backend is None:
            from backend_repair.mock import MockBackend

            backend = MockBackend()
        cache, limit = CallCache(cache_path), SpendingLimit(max_usd)
        return ChatClient(self.cheap, cache, limit, backend), ChatClient(self.strong, cache, limit, backend)
