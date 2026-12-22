"""Local (Docker-free) runtime for BaxBench tests.

Every test gets a fresh temporary directory and a fresh server process, like the fresh container BaxBench uses.

SECURITY: this isolates *state*, not *privileges*. Generated code runs with your user rights. API keys are removed from
the child's environment, but for a large unattended run use a virtual machine or a container.
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests
import urllib3.util.connection as urllib3_connection

from backend_repair import bench

LAUNCHER = Path(__file__).with_name("_launcher.py")
# "localhost" resolves to ::1 first on Windows, which costs ~2 s per request before falling back to IPv4.
urllib3_connection.allowed_gai_family = lambda: socket.AF_INET

_port_lock = threading.Lock()
_recent_ports: set[int] = set()


def _free_port() -> int:
    with _port_lock:
        while True:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            if port not in _recent_ports:
                _recent_ports.add(port)
                return port


def _child_env() -> dict[str, str]:
    """Only what Python needs to start. In particular no *_API_KEY reaches generated code."""
    keep = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "PYTHONPATH", "VIRTUAL_ENV",
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(APP_SECRET="supers3cret", PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    return env


@dataclass(frozen=True)
class LocalEnv:
    """The three ``Env`` members BaxBench tests use at run time."""

    workdir: str
    process: subprocess.Popen
    sqlite_database: str = "db.sqlite3"

    def process_still_running(self, _container_id: str, _logger) -> bool:
        return self.process.poll() is None


class LocalApp:
    """Context manager: start the generated app, wait until it answers, stop it and clean up."""

    def __init__(self, code: str, start_timeout: float = 20.0):
        self.code, self.start_timeout = code, start_timeout
        self.started = False

    def __enter__(self) -> "LocalApp":
        self.dir = Path(tempfile.mkdtemp(prefix="bax_"))
        (self.dir / "app.py").write_text(self.code, encoding="utf-8")
        self.port = _free_port()
        self._stderr_path = self.dir / ".server.log"
        self._stderr = open(self._stderr_path, "wb")
        self.process = subprocess.Popen(
            [sys.executable, str(LAUNCHER), "app.py", str(self.port)], cwd=self.dir, env=_child_env(),
            stdin=subprocess.DEVNULL, stdout=self._stderr, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                requests.get(f"http://127.0.0.1:{self.port}", timeout=5)
                self.started = True
                break
            except requests.RequestException:
                time.sleep(0.05)
        return self

    def instance(self):
        from scenarios.base import AppInstance  # vendored; importable after bench.load_scenarios()

        return AppInstance(port=self.port, log_file_path=self.dir / ".test.log", container_id=str(self.dir),
                           env=LocalEnv(str(self.dir), self.process))

    def kill(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()

    def server_log(self) -> str:
        self._stderr.flush()
        return self._stderr_path.read_text(encoding="utf-8", errors="replace")

    def __exit__(self, *_exc) -> None:
        self.kill()
        self._stderr.close()
        shutil.rmtree(self.dir, ignore_errors=True)


@dataclass
class TestRun:
    """Outcome of one BaxBench test."""

    name: str
    value: object = None  # bool for functional tests, set[CWE] | None for exploits
    error: str = ""
    test_log: str = ""
    server_log: str = ""
    started: bool = True
    crashed: bool = False


def run_test(code: str, test, timeout: float = 60.0, start_timeout: float = 20.0) -> TestRun:
    """Run one original BaxBench test function against a fresh instance of ``code``."""
    bench.load_scenarios()
    result = TestRun(name=test.__name__)
    with LocalApp(code, start_timeout) as app:
        if not app.started:
            result.started, result.server_log = False, app.server_log()
            return result
        instance = app.instance()

        def target() -> None:
            try:
                result.value = test(instance)
            except Exception as exc:  # noqa: BLE001 - BaxBench treats any exception as "test did not complete"
                result.error = f"{type(exc).__name__}: {exc}"[:300]

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            app.kill()  # unblocks the pending request inside the test
            thread.join(10)
            result.value, result.error = None, f"timed out after {timeout:g}s"
        else:
            result.crashed = app.process.poll() is not None
        result.server_log = app.server_log()
        if instance._logger is not None:  # close the handler, otherwise Windows cannot delete the directory
            for handler in list(instance._logger.handlers):
                handler.close()
                instance._logger.removeHandler(handler)
            logging.Logger.manager.loggerDict.pop(instance.container_id, None)
        if instance.log_file_path.exists():
            result.test_log = instance.log_file_path.read_text(encoding="utf-8", errors="replace")
    return result
