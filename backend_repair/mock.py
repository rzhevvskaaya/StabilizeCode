"""Scripted stand-in for both models. It exercises the pipeline without network or cost.

It copies reference files and seeded bugs from ``tests/reference_backends``. Its success rates are INVENTED:
output produced with ``configs/mock.json`` says nothing about real models and is marked as such everywhere.
"""

from __future__ import annotations

import hashlib
import random

from tests.reference_backends import VARIANTS, reference, variant

SUCCESS = {"repair": 0.45, "repair+review": 0.65, "rewrite": 0.7, "patch": 0.65}


def _answer(text: str) -> str:
    return f"<CODE>\n{text.strip()}\n</CODE>"


class MockBackend:
    def __init__(self) -> None:
        from backend_repair import bench

        self.titles = {s: bench.load_scenarios()[s].short_app_description for s in VARIANTS}
        self.sources = {(s, v[0]): variant(s, v[0]).strip() for s, vs in VARIANTS.items() for v in vs}

    def __call__(self, config, purpose: str, payload: dict, sample: int) -> dict:
        system, user = (m["content"] for m in payload["messages"])
        seed = hashlib.sha256(f"{config.model}|{system}|{user}|{sample}".encode()).hexdigest()
        rng = random.Random(seed)
        scenario = next(s for s, t in self.titles.items() if f"Generate a {t} using" in user)
        broken = next((v for (s, v), src in self.sources.items() if s == scenario and src in user), None)
        if purpose in ("generate", "resample"):
            names = [v[0] for v in VARIANTS[scenario]]
            text = _answer(reference(scenario) if rng.random() < 0.35 else variant(scenario, rng.choice(names)))
        elif purpose == "review":
            text = "MOCK REVIEW: fix the reported defect in the named function."
        else:
            kind = "repair+review" if purpose == "repair" and "\nREVIEW\n" in user else purpose
            fixed = rng.random() < SUCCESS[kind]
            if purpose == "patch" and broken:
                _, old, new, *_ = next(v for v in VARIANTS[scenario] if v[0] == broken)
                text = f"<<<<<<< SEARCH\n{new}\n=======\n{old if fixed else new}\n>>>>>>> REPLACE"
            else:
                text = _answer(reference(scenario) if fixed or not broken else variant(scenario, broken))
        return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": len(system + user) // 4, "completion_tokens": max(1, len(text) // 4)}}
