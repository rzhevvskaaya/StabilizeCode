"""Child process executed by ``sandbox.run_inputs``. Standard library only.

Protocol: argv[1] = job pickle, argv[2] = results JSONL path. The child appends one JSON line per
finished test (flushed immediately), so the parent keeps partial results when it has to kill us.
The parent enforces the per-test timeout (portable: works on Windows too).
"""

import base64
import copy
import hashlib
import io
import json
import math
import os
import pickle
import sys
import traceback


def _equal(a, b, atol):
    if isinstance(a, float) or isinstance(b, float):
        try:
            fa, fb = float(a), float(b)
        except (TypeError, ValueError):
            return False
        if math.isnan(fa) and math.isnan(fb):
            return True
        if math.isinf(fa) or math.isinf(fb):
            return fa == fb
        return math.isclose(fa, fb, rel_tol=1e-7, abs_tol=atol)
    if type(a) is not type(b) and not (isinstance(a, (int, bool)) and isinstance(b, (int, bool))):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_equal(x, y, atol) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k], atol) for k in a)
    try:
        return bool(a == b)
    except Exception:
        return False


def _is_root(entry_point, args, got):
    """HumanEval/32 ``find_zero``: a cubic can have several roots and any of them is correct (as in EvalPlus)."""
    if entry_point != "find_zero":
        return False
    try:
        return abs(sum(c * float(got) ** i for i, c in enumerate(args[0]))) <= 1e-4
    except Exception:
        return False


def _short(obj, n=300):
    try:
        s = repr(obj)
    except Exception:
        s = "<unrepresentable>"
    return s if len(s) <= n else s[:n] + "...<truncated>"


def _guard():
    """Very light reliability guard (NOT a security boundary - run inside Docker for real isolation)."""
    try:
        import resource

        mem = JOB.get("mem_limit_mb", 1024) * 1024 * 1024
        for lim, val in ((resource.RLIMIT_AS, mem), (resource.RLIMIT_FSIZE, 20 * 1024 * 1024)):
            try:
                resource.setrlimit(lim, (val, val))
            except (ValueError, OSError):
                pass
        cpu = int(JOB.get("cpu_limit_s", 300))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    except ImportError:
        pass
    import builtins
    import shutil
    import subprocess

    builtins.exit = None
    builtins.quit = None
    for name in ("system", "kill", "killpg", "fork", "forkpty", "remove", "removedirs", "rmdir",
                 "unlink", "rename", "renames", "truncate", "chmod", "chown", "putenv"):
        if hasattr(os, name):
            setattr(os, name, None)
    shutil.rmtree = None
    shutil.move = None
    subprocess.Popen = None


def main():
    global JOB
    with open(sys.argv[1], "rb") as f:
        JOB = pickle.load(f)
    out = open(sys.argv[2], "a", buffering=1, encoding="utf-8")

    def emit(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    real_stdout, real_stderr = sys.stdout, sys.stderr
    sys.stdin = io.StringIO("")
    sys.stdout = io.StringIO()
    sys.stderr = io.StringIO()
    _guard()

    ns = {"__name__": "candidate_module"}
    try:
        exec(compile(JOB["code"], "<candidate>", "exec"), ns)
        fn = ns[JOB["entry_point"]]
    except BaseException as exc:  # noqa: BLE001
        emit({"event": "fatal", "type": type(exc).__name__, "msg": _short(str(exc), 300)})
        return
    emit({"event": "loaded"})

    inputs, expected, atol = JOB["inputs"], JOB["expected"], JOB["atol"]
    for i in range(JOB["start"], len(inputs)):
        args = copy.deepcopy(inputs[i])
        rec = {"i": i}
        try:
            got = fn(*args)
        except BaseException as exc:  # noqa: BLE001
            tb = traceback.extract_tb(exc.__traceback__)
            line = tb[-1].lineno if tb else None
            rec.update(status="error", exc=type(exc).__name__, msg=_short(str(exc), 200), lineno=line,
                       got_hash=hashlib.sha1(type(exc).__name__.encode()).hexdigest()[:10])
        else:
            rec["got_hash"] = hashlib.sha1(_short(got, 2000).encode()).hexdigest()[:10]
            if expected is None:  # recording mode (canonical solution)
                rec.update(status="pass", out_b64=base64.b64encode(pickle.dumps(got)).decode())
            else:
                ok = _equal(got, expected[i], atol) or _is_root(JOB["entry_point"], inputs[i], got)
                rec["status"] = "pass" if ok else "wrong"
                if not ok:
                    rec["got"] = _short(got, JOB.get("max_repr", 200))
        emit(rec)
        if rec["status"] != "pass" and JOB["stop_on_first_fail"]:
            return


if __name__ == "__main__":
    try:
        main()
    finally:
        os._exit(0)
