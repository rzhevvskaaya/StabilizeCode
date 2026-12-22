"""Chat client for DeepSeek and OpenAI with exact cost accounting, a replay cache and a hard spending limit.

Plain HTTP (``requests``) is used because the two providers need different parameters:

* DeepSeek: thinking is ON by default and must be switched off explicitly for the cheap model;
* OpenAI:   the limit is ``max_completion_tokens`` and it includes hidden reasoning tokens, which are billed as output.
  With reasoning enabled, a "75-token hint" can cost thousands of tokens, so reasoning effort is part of the config.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import requests


class BudgetExceeded(RuntimeError):
    """The run reached its spending limit. Finished calls stay in the cache."""


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens."""

    input: float
    output: float
    cached_input: float | None = None

    def cost(self, tokens_in: int, tokens_out: int, cached_in: int = 0) -> float:
        cached_rate = self.input if self.cached_input is None else self.cached_input
        return ((tokens_in - cached_in) * self.input + cached_in * cached_rate + tokens_out * self.output) / 1e6


@dataclass(frozen=True)
class ModelConfig:
    role: str  # "cheap" | "strong"
    provider: str  # "deepseek" | "openai" | "openai_compatible" (vLLM, LiteLLM, university proxies) | "mock"
    model: str
    base_url: str
    api_key_env: str
    price: Price
    reasoning_effort: str | None = None  # OpenAI reasoning models
    thinking: bool = False  # DeepSeek
    send_temperature: bool = True
    extra_body: dict | None = None  # sent as is, e.g. {"chat_template_kwargs": {"enable_thinking": false}} for Qwen


@dataclass
class Call:
    role: str
    model: str
    purpose: str
    text: str
    tokens_in: int
    tokens_out: int  # everything billed as output, hidden reasoning included
    reasoning_tokens: int
    cached_in: int
    latency_s: float
    finish_reason: str
    usd: float  # list price, no cache discount: independent of the order of the runs
    usd_billed: float  # with the provider's cache discount
    replayed: bool = field(default=False, compare=False)

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"


class SpendingLimit:
    def __init__(self, max_usd: float):
        self.max_usd, self.spent = max_usd, 0.0
        self._lock = threading.Lock()

    def check(self) -> None:
        if self.spent >= self.max_usd:
            raise BudgetExceeded(f"spending limit of ${self.max_usd:.2f} reached (spent ${self.spent:.4f})")

    def add(self, usd: float) -> None:
        with self._lock:
            self.spent += usd


class CallCache:
    """Append-only JSONL keyed by the full request, so an interrupted run resumes without paying twice."""

    def __init__(self, path: Path | None):
        self.path, self._lock, self._data = path, threading.Lock(), {}
        if path and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    self._data[row["key"]] = row["call"]
                except (json.JSONDecodeError, KeyError):
                    continue  # a line cut off by an interrupted run

    @staticmethod
    def key(payload: dict, sample: int) -> str:
        return hashlib.sha256(json.dumps([payload, sample], sort_keys=True).encode()).hexdigest()

    def get(self, key: str) -> Call | None:
        with self._lock:
            row = self._data.get(key)
        return Call(**{**row, "replayed": True}) if row else None

    def put(self, key: str, call: Call) -> None:
        row = {k: v for k, v in asdict(call).items() if k != "replayed"}
        with self._lock:
            self._data[key] = row
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"key": key, "call": row}, ensure_ascii=False) + "\n")


class ChatClient:
    """One model. ``backend`` replaces the HTTP call in tests and mock runs."""

    def __init__(self, config: ModelConfig, cache: CallCache, limit: SpendingLimit, backend=None, max_retries: int = 6,
                 timeout: float = 300.0):
        self.config, self.cache, self.limit, self.backend = config, cache, limit, backend
        self.max_retries, self.timeout = max_retries, timeout

    def payload(self, system: str, user: str, max_tokens: int, temperature: float) -> dict:
        c = self.config
        body: dict = {"model": c.model,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if c.provider == "openai":
            body["max_completion_tokens"] = max_tokens
            if c.reasoning_effort:
                body["reasoning_effort"] = c.reasoning_effort
        else:
            body["max_tokens"] = max_tokens
            if c.provider == "deepseek":
                body["thinking"] = {"type": "enabled" if c.thinking else "disabled"}
        if c.send_temperature and not c.thinking:
            body["temperature"] = temperature
        if c.extra_body:
            body.update(json.loads(json.dumps(c.extra_body)))
        return body

    def chat(self, purpose: str, system: str, user: str, *, max_tokens: int, temperature: float = 0.0,
             sample: int = 0) -> Call:
        """``sample`` separates independent draws of the same request in the cache."""
        payload = self.payload(system, user, max_tokens, temperature)
        key = self.cache.key(payload, sample)
        hit = self.cache.get(key)
        if hit:
            hit.purpose = purpose
            return hit
        self.limit.check()
        started = time.monotonic()
        data = self.backend(self.config, purpose, payload, sample) if self.backend else self._post(payload)
        call = self._to_call(purpose, data, time.monotonic() - started)
        self.limit.add(call.usd_billed)
        self.cache.put(key, call)
        return call

    def _to_call(self, purpose: str, data: dict, latency: float) -> Call:
        choice, usage = data["choices"][0], data.get("usage") or {}
        if "prompt_tokens" not in usage or "completion_tokens" not in usage:
            raise LLMError(f"{self.config.model}: the provider returned no token usage, cost cannot be computed")
        tokens_in, tokens_out = usage["prompt_tokens"], usage["completion_tokens"]
        cached = usage.get("prompt_cache_hit_tokens") \
            or (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        price = self.config.price
        return Call(self.config.role, self.config.model, purpose, choice["message"].get("content") or "", tokens_in,
                    tokens_out, reasoning, cached, round(latency, 3), choice.get("finish_reason") or "stop",
                    price.cost(tokens_in, tokens_out), price.cost(tokens_in, tokens_out, cached))

    def _post(self, payload: dict) -> dict:
        c = self.config
        key = os.getenv(c.api_key_env)
        if not key:
            raise LLMError(f"{c.api_key_env} is empty. The {c.role} model {c.model} needs it: add the line "
                           f"{c.api_key_env}=<your key> to .env (or use another --config).")
        url = f"{c.base_url.rstrip('/')}/chat/completions"
        error, dropped = "", False
        for attempt in range(self.max_retries):
            try:
                r = requests.post(url, json=payload, headers={"Authorization": f"Bearer {key}"}, timeout=self.timeout)
            except requests.RequestException as exc:
                error = f"{type(exc).__name__}: cannot reach {c.base_url} ({str(exc)[:150]})"
            else:
                if r.ok:
                    try:
                        return r.json()
                    except ValueError:
                        raise LLMError(f"{c.model}: {c.base_url} did not answer with JSON. Does base_url end with /v1? "
                                       f"Answer starts: {r.text[:200]!r}") from None
                error = f"HTTP {r.status_code}: {r.text[:400]}"
                if r.status_code in (401, 403):
                    raise LLMError(f"{c.model}: {c.base_url} rejected the key in {c.api_key_env} ({error}). "
                                   f"Check that this variable holds the key for this server."
                                   + (" For OpenAI use a key from platform.openai.com (it starts with sk-proj- or sk-); "
                                      "a university or proxy key needs its own base_url in the config."
                                      if "api.openai.com" in c.base_url else ""))
                optional = [k for k in ("reasoning_effort", "temperature") if k in payload and k in r.text]
                if r.status_code in (400, 422) and optional:
                    # e.g. a model that does not accept reasoning_effort="none": retry without that parameter
                    payload = {k: v for k, v in payload.items() if k not in optional}
                    print(f"  note: {c.model} refused {optional}; retrying without them.", flush=True)
                    continue
                if r.status_code in (400, 422) and c.extra_body and not dropped:
                    # e.g. a LiteLLM proxy that rejects chat_template_kwargs: retry once without the extra fields
                    payload = {k: v for k, v in payload.items() if k not in c.extra_body}
                    dropped = True
                    print(f"  note: {c.base_url} refused {sorted(c.extra_body)}; retrying without them. "
                          "Thinking may stay on and cost more.", flush=True)
                    continue
                if r.status_code in (400, 404) and "model" in r.text.lower():
                    raise LLMError(f"{c.model}: {error}\n{self._available_models(key)}")
                if r.status_code < 500 and r.status_code not in (408, 409, 429):
                    break  # wrong parameter: retrying cannot help
            time.sleep(min(2**attempt, 30) * (0.5 + random.random() / 2))
        raise LLMError(f"{c.model}: {error}")

    def _available_models(self, key: str) -> str:
        try:
            r = requests.get(f"{self.config.base_url.rstrip('/')}/models", headers={"Authorization": f"Bearer {key}"},
                             timeout=30)
            ids = sorted(m["id"] for m in r.json().get("data", []))
        except Exception:  # noqa: BLE001 - only a hint for the user
            return "Could not list the server's models."
        return "Models this server offers: " + (", ".join(ids) if ids else "none listed")
