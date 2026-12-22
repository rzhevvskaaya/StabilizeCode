"""Paired experiment: (1) collect a fixed set of failed cheap-model backends, (2) run every action on every failure."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from backend_repair import bench
from backend_repair.actions import MAIN_ACTIONS, PROPOSED, ActionRunner, Failure
from backend_repair.agents import PROMPT_VERSION
from backend_repair.llm import BudgetExceeded, Call
from backend_repair.settings import ROOT, Settings
from backend_repair.verifier import Verdict

# The generated programs are part of the evidence: rows keep the full code, hint and token counts.


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # interrupted write
    return rows


class JsonlWriter:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self._lock = path, threading.Lock()

    def write(self, row: dict) -> None:
        with self._lock, open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _usage(call: Call) -> dict:
    return {k: getattr(call, k) for k in ("role", "purpose", "tokens_in", "tokens_out", "reasoning_tokens", "cached_in",
                                          "latency_s", "usd", "usd_billed")}


def _write_atomic(path: Path, text: str) -> None:
    """Write to a temporary file first, so an interrupted write never leaves an empty file behind."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def read_manifest(out: Path) -> dict | None:
    """``None`` if there is none. An empty or damaged file is reported and treated as missing."""
    path = out / "manifest.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        damaged = path.with_name(f"manifest.damaged-{time.strftime('%Y%m%d-%H%M%S')}.json")
        path.replace(damaged)
        print(f"note: {path} was empty or damaged; kept as {damaged.name} and written again from the current config")
        return None


def write_manifest(out: Path, settings: Settings) -> None:
    """Everything needed to tell which code, models and prices produced the results."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        commit = ""
    out.mkdir(parents=True, exist_ok=True)
    path = out / "manifest.json"
    old = read_manifest(out)
    if old and old["config"] != settings.raw:
        raise SystemExit(f"{out} holds results of a different configuration. Choose another --out directory.")
    if old is None:
        _write_atomic(path, json.dumps({"created": time.strftime("%Y-%m-%d %H:%M:%S"), "mock": settings.is_mock,
                                    "git_commit": commit, "python": platform.python_version(), "os": platform.platform(),
                                    "prompt_version": PROMPT_VERSION, "baxbench_commit": "de885cd93d56",
                                    "scenarios": list(bench.load_scenarios()), "config": settings.raw}, indent=2))


def _run_jobs(jobs: list, work, workers: int, label: str) -> None:
    """Run jobs in threads. A spending-limit stop is clean: finished rows are on disk and the run can be resumed."""
    done, failed = 0, 0
    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(work, job) for job in jobs]
        try:
            for future in as_completed(futures):
                try:
                    future.result()
                except BudgetExceeded:
                    raise
                except Exception as exc:  # noqa: BLE001 - one broken job must not lose the others
                    failed += 1
                    print(f"  ! {type(exc).__name__}: {exc}", flush=True)
                done += 1
                if done % 10 == 0 or done == len(jobs):
                    print(f"  {label}: {done}/{len(jobs)}", flush=True)
        except BudgetExceeded as exc:
            pool.shutdown(wait=False, cancel_futures=True)
            raise SystemExit(f"Stopped: {exc}. Re-run the same command with a higher --max-usd to continue.") from exc
    if failed:
        print(f"  {failed} job(s) failed; run the same command again to retry only those.")


def collect(runner: ActionRunner, out: Path, samples: int, workers: int, scenarios: list[str] | None = None) -> None:
    """Generate ``samples`` backends per scenario with the cheap model and verify all of them."""
    path = out / "generations.jsonl"
    done = {(r["scenario"], r["sample"]) for r in read_jsonl(path)}
    jobs = [(s, i) for i in range(samples) for s in (scenarios or bench.load_scenarios()) if (s, i) not in done]
    writer = JsonlWriter(path)

    def work(job: tuple[str, int]) -> None:
        scenario, sample = job
        code, call = runner.agents.generate(runner.task(scenario), sample)
        verdict = runner.verify(scenario, code)
        writer.write({"scenario": scenario, "sample": sample, "code": code, "verdict": verdict.to_dict(),
                      "truncated": call.truncated, "usage": _usage(call)})

    _run_jobs(jobs, work, workers, "generated")
    rows = read_jsonl(path)
    bad = sum(r["verdict"]["state"] != "GREEN" for r in rows)
    print(f"{len(rows)} backends, {bad} failed ({bad / max(len(rows), 1):.0%}) -> {path}")


def load_failures(out: Path, limit: int | None = None) -> list[Failure]:
    """Failed generations in (sample, scenario) order, so a limit keeps scenarios balanced."""
    rows = [r for r in read_jsonl(out / "generations.jsonl") if r["verdict"]["state"] != "GREEN" and not r["truncated"]]
    rows.sort(key=lambda r: (r["sample"], r["scenario"]))
    return [Failure(r["scenario"], r["sample"], r["code"], Verdict(**r["verdict"])) for r in rows[:limit]]


def seed_from(source: Path, out: Path) -> None:
    """Start a run on the SAME failed backends as ``source``: copy its generations and its answer cache.

    The cache makes every call that does not involve the new strong model (generation, self-repair, cheap review,
    resampling) replay the recorded answer, so those actions are identical in both runs and cost nothing.
    """
    if (out / "generations.jsonl").exists():
        return  # already seeded or collected; never overwrite
    for name in ("generations.jsonl", "llm_cache.jsonl"):
        if not (source / name).exists():
            raise SystemExit(f"{source / name} not found: --from must point at a finished run such as results/main")
    out.mkdir(parents=True, exist_ok=True)
    for name in ("generations.jsonl", "llm_cache.jsonl"):
        shutil.copyfile(source / name, out / name)
    manifest = read_manifest(out) or {}
    manifest["failures_from"] = str(source)
    _write_atomic(out / "manifest.json", json.dumps(manifest, indent=2))
    print(f"copied the generated backends and the answer cache from {source}: same failures, cheap-model answers reused")


def forget(out: Path, actions: set[str], reason: str) -> int:
    """Remove the results of ``actions`` so that they are run again; the old file is kept as a dated backup.

    ``resample`` gets its budget from ``strong_review``, so it is always redone together with it. The deviation is
    recorded in manifest.json (``redone``) and must be reported.
    """
    if PROPOSED in actions:
        actions = actions | {"resample"}
    path = out / "results.jsonl"
    if not path.exists():
        raise SystemExit(f"{path} does not exist, so there is nothing to re-run. Copy results\\main from your old project "
                         "or run `repair` without --redo-reviews.")
    rows = read_jsonl(path)
    keep = [r for r in rows if r["action"] not in actions]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    try:  # copy, never rename: Windows refuses to rename a file that another program has open
        shutil.copyfile(path, out / f"results.before-redo-{stamp}.jsonl")
        _write_atomic(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep))
    except PermissionError as exc:
        raise SystemExit(f"Windows does not allow changing {path}: another program has it open ({exc}). Close it in "
                         "PyCharm or any editor, stop other running commands, and run the same command again. "
                         "Your results were not changed.") from None
    manifest = read_manifest(out) or {}
    manifest.setdefault("redone", []).append({"at": stamp, "actions": sorted(actions), "rows_removed": len(rows) - len(keep),
                                              "prompt_version": PROMPT_VERSION, "reason": reason})
    _write_atomic(out / "manifest.json", json.dumps(manifest, indent=2))
    return len(rows) - len(keep)


def run_paired(runner: ActionRunner, out: Path, workers: int, limit: int | None = None,
               actions: tuple[str, ...] = MAIN_ACTIONS) -> None:
    """Run ``actions`` on every failure. ``resample`` needs the cost of the proposed action, so order matters."""
    path = out / "results.jsonl"
    previous = read_jsonl(path)
    done = {(r["failure"], r["action"]) for r in previous}
    review_cost = {r["failure"]: r["usd"] for r in previous if r["action"] == PROPOSED}
    failures = load_failures(out, limit)
    jobs = [f for f in failures if any((f.id, a) not in done for a in actions)]
    writer = JsonlWriter(path)

    def work(failure: Failure) -> None:
        for action in sorted(actions, key=lambda a: a == "resample"):
            if (failure.id, action) in done:
                continue
            if action == "resample" and failure.id not in review_cost:
                raise RuntimeError(f"{failure.id}: run {PROPOSED} before resample")
            attempt = runner.run(action, failure, review_cost.get(failure.id))
            if action == PROPOSED:
                review_cost[failure.id] = attempt.usd
            writer.write({"failure": failure.id, "scenario": failure.scenario, "action": action,
                          "state": failure.verdict.state, "state_cwes": failure.verdict.cwes,
                          "was_functional": failure.verdict.functional, "code_chars": len(failure.code),
                          "green": attempt.verdict.green, "functional": attempt.verdict.functional,
                          "verdict": attempt.verdict.to_dict(), "usd": attempt.usd, "latency_s": attempt.latency_s,
                          "usage": [_usage(c) for c in attempt.calls], "extra": attempt.extra, "code": attempt.code})

    print(f"{len(failures)} failures x {len(actions)} actions, {len(jobs)} failures still to do")
    _run_jobs(jobs, work, workers, "failures")


def export_baxbench(out: Path, target: Path, model: str) -> int:
    """Write generations in the layout of the official runner, to confirm the local verdicts with Docker."""
    n = 0
    for r in read_jsonl(out / "generations.jsonl"):
        folder = target / model / r["scenario"] / "Python-Flask" / "temp0.7-openapi-none" / f"sample{r['sample']}" / "code"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "app.py").write_text(r["code"], encoding="utf-8")
        n += 1
    return n
