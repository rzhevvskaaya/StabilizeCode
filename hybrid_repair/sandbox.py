"""Subprocess sandbox that runs candidate code on a list of inputs.

* Per-test timeout is enforced by the parent (kill + restart after the hanging test) so it also
  works on Windows. Memory / CPU limits via ``resource`` where available (Linux / macOS).
* This is a *reliability* guard, not a security boundary. Model-written code is untrusted:
  for the real experiment run the whole thing inside Docker / a throw-away VM.
"""

from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

_RUNNER = Path(__file__).with_name("_sandbox_runner.py")
MAX_TIMEOUT_RESTARTS = 8


@dataclass
class SandboxResult:
    tests: list[dict] = field(default_factory=list)  # one dict per input, same order
    fatal: str | None = None  # load-time failure of the candidate (SyntaxError, NameError, ...)
    fatal_type: str | None = None

    @property
    def n_pass(self) -> int:
        return sum(1 for t in self.tests if t["status"] == "pass")

    @property
    def all_pass(self) -> bool:
        return self.fatal is None and bool(self.tests) and all(t["status"] == "pass" for t in self.tests)


def _read_lines(path: str) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass  # half-written line from a killed child
    except FileNotFoundError:
        pass
    return out


def run_inputs(
    code: str,
    entry_point: str,
    inputs: list,
    expected: list | None = None,
    atol: float = 0.0,
    per_test_timeout_s: float = 3.0,
    total_timeout_s: float = 120.0,
    mem_limit_mb: int = 1024,
    stop_on_first_fail: bool = False,
    max_repr: int = 200,
) -> SandboxResult:
    """Run ``entry_point`` from ``code`` on ``inputs``.

    ``expected=None`` => recording mode: every call is expected to succeed and its pickled return
    value is stored under ``out_b64`` (used once to build the ground truth from the canonical
    solution). Otherwise each result is compared to ``expected[i]`` inside the child process.
    """
    n = len(inputs)
    statuses: dict[int, dict] = {}
    fatal = fatal_type = None
    deadline = time.monotonic() + total_timeout_s
    start = 0
    restarts = 0

    with tempfile.TemporaryDirectory(prefix="hr_sbx_") as tmp:
        res_path = os.path.join(tmp, "results.jsonl")
        while start < n and fatal is None:
            job = dict(
                code=code, entry_point=entry_point, inputs=inputs, expected=expected, atol=atol,
                start=start, stop_on_first_fail=stop_on_first_fail, mem_limit_mb=mem_limit_mb,
                cpu_limit_s=int(total_timeout_s) + 10, max_repr=max_repr,
            )
            job_path = os.path.join(tmp, f"job_{start}.pkl")
            with open(job_path, "wb") as f:
                pickle.dump(job, f)
            open(res_path, "w").close()

            proc = subprocess.Popen(
                [sys.executable, "-I", str(_RUNNER), job_path, res_path],
                cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            last_progress = time.monotonic()
            last_size = 0
            timed_out_index: int | None = None
            while proc.poll() is None:
                time.sleep(0.01)
                try:
                    size = os.path.getsize(res_path)
                except OSError:
                    size = 0
                if size != last_size:  # file grew => the child finished another test
                    last_size = size
                    last_progress = time.monotonic()
                now = time.monotonic()
                if now > deadline:
                    timed_out_index = -1
                elif now - last_progress > per_test_timeout_s + (1.0 if last_size == 0 else 0.0):
                    timed_out_index = 1
                if timed_out_index is not None:
                    proc.kill()
                    proc.wait()
                    break

            lines = _read_lines(res_path)
            next_start = start
            for rec in lines:
                if rec.get("event") == "fatal":
                    fatal, fatal_type = f"{rec['type']}: {rec['msg']}", rec["type"]
                elif "i" in rec:
                    statuses[rec["i"]] = rec
                    next_start = max(next_start, rec["i"] + 1)

            if fatal:
                break
            if timed_out_index == -1:  # global deadline
                break
            if timed_out_index == 1:  # a single test hung: mark it, restart after it
                if next_start < n:
                    statuses[next_start] = {"i": next_start, "status": "timeout", "got_hash": "timeout"}
                    next_start += 1
                restarts += 1
                if restarts > MAX_TIMEOUT_RESTARTS:
                    break
                if stop_on_first_fail:
                    break
            elif proc.returncode not in (0, None) and next_start == start:
                # crashed without producing anything (e.g. MemoryError kill, segfault)
                statuses[next_start] = {"i": next_start, "status": "error", "exc": "ProcessCrash",
                                        "msg": f"child exit {proc.returncode}", "got_hash": "crash"}
                next_start += 1
            elif stop_on_first_fail and statuses and any(s["status"] != "pass" for s in statuses.values()):
                break
            elif next_start == start:
                break  # finished with no progress; avoid infinite loop
            start = next_start

    if fatal:
        return SandboxResult(tests=[], fatal=fatal, fatal_type=fatal_type)

    tests = []
    for i in range(n):
        if i in statuses:
            tests.append(statuses[i])
        elif stop_on_first_fail and any(s["status"] != "pass" for s in statuses.values()):
            break  # intentionally not run
        else:
            tests.append({"i": i, "status": "not_run", "got_hash": "not_run"})
    return SandboxResult(tests=tests)
