"""Role-based LLM client with exact token accounting, retries and an on-disk call cache.

Every call returns an :class:`LLMCall` with *separate* input/output token counts and the role
(weak / strong), so costs can be (re)computed under any tariff after the fact.

Cache: a JSONL file keyed by sha1(model, messages, temperature, max_tokens, seed). A cached call
keeps the token counts of the original call, so re-running is free but cost accounting is unchanged.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from stabilization_loop.reasoning import remove_reasoning_tags  # reuse the original pipeline helper

from hybrid_repair.config import ModelSpec


@dataclass
class LLMCall:
    role: str  # "weak" | "strong"
    model: str
    text: str
    input_tokens: int
    output_tokens: int
    finish_reason: str  # "stop" | "length" | ...
    usage_estimated: bool = False
    cached: bool = False

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"

    def usage(self) -> dict:
        return {"role": self.role, "in": self.input_tokens, "out": self.output_tokens}


def _approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class LLMClient:
    def __init__(self, spec: ModelSpec, cache_path: Path | None = None, max_retries: int = 5,
                 mock_backend=None):
        self.spec = spec
        self.max_retries = max_retries
        self._client = None
        self._mock = mock_backend
        self._cache: dict[str, dict] = {}
        self._cache_path = cache_path
        self._lock = threading.Lock()
        if cache_path and Path(cache_path).exists():
            for line in Path(cache_path).read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    self._cache[row["key"]] = row["call"]

    # ------------------------------------------------------------------ helpers
    def _key(self, messages, temperature, max_tokens, seed) -> str:
        blob = json.dumps([self.spec.model, messages, temperature, max_tokens, seed], sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()

    def _openai(self):
        if self._client is None:
            from openai import OpenAI

            if not self.spec.api_key or not self.spec.base_url:
                raise RuntimeError(
                    f"Missing credentials for the {self.spec.role} model: set "
                    f"{self.spec.role.upper()}_API_KEY / {self.spec.role.upper()}_BASE_URL in .env"
                )
            self._client = OpenAI(api_key=self.spec.api_key, base_url=self.spec.base_url)
        return self._client

    # ------------------------------------------------------------------ main API
    def chat(self, system: str, user: str, *, temperature: float, max_tokens: int,
             seed: int | None = None) -> LLMCall:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        key = self._key(messages, temperature, max_tokens, seed)
        with self._lock:
            hit = self._cache.get(key)
        if hit:
            return LLMCall(**{**hit, "cached": True})

        if self._mock is not None:
            call = self._mock.complete(self.spec, system, user, temperature, max_tokens, seed)
        else:
            call = self._call_api(messages, temperature, max_tokens, seed)

        with self._lock:
            self._cache[key] = asdict(call)
            if self._cache_path:
                Path(self._cache_path).parent.mkdir(parents=True, exist_ok=True)
                with open(self._cache_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"key": key, "call": asdict(call)}, ensure_ascii=False) + "\n")
        return call

    def _call_api(self, messages, temperature, max_tokens, seed) -> LLMCall:
        client = self._openai()
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                kwargs = dict(model=self.spec.model, messages=messages)
                if "api.openai.com" in self.spec.base_url and self.spec.model.startswith(("gpt-5", "gpt-6", "o")):
                    # reasoning models: other name for the limit, no temperature, hidden reasoning switched off
                    kwargs.update(max_completion_tokens=max_tokens, reasoning_effort="none")
                else:
                    kwargs.update(max_tokens=max_tokens, temperature=temperature)
                    if seed is not None:
                        kwargs["seed"] = seed
                if "api.deepseek.com" in self.spec.base_url:  # thinking is on by default
                    kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
                resp = client.chat.completions.create(**kwargs)
                choice = resp.choices[0]
                text = remove_reasoning_tags(choice.message.content or "")
                usage = getattr(resp, "usage", None)
                if usage and usage.prompt_tokens is not None:
                    tin, tout, est = usage.prompt_tokens, usage.completion_tokens, False
                else:  # provider did not report usage -> rough estimate, flagged in the log
                    tin = _approx_tokens("".join(m["content"] for m in messages))
                    tout, est = _approx_tokens(text), True
                return LLMCall(self.spec.role, self.spec.model, text, tin, tout,
                               choice.finish_reason or "stop", usage_estimated=est)
            except Exception as exc:  # noqa: BLE001 - network / rate limit / 5xx
                last_exc = exc
                time.sleep(min(2**attempt, 30))
        raise RuntimeError(f"{self.spec.role} model failed after {self.max_retries} attempts: {last_exc}")
