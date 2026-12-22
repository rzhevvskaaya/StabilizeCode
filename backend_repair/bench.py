"""Access to the vendored BaxBench scenarios without the Docker SDK.

BaxBench's modules call ``docker.from_env()`` at import time and reach into the container for a few checks
(read the SQLite file, add a table with a secret). We install a stub ``docker`` module and replace exactly
those helpers with local-directory versions. Tests and exploits themselves are the unmodified originals.
"""

from __future__ import annotations

import importlib
import sqlite3
import sys
import threading
import types
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

VENDOR = Path(__file__).resolve().parent.parent / "vendor" / "baxbench" / "src"

# The 15 of 28 scenarios whose checks need only HTTP + the app's own directory. The other 13 write to the container
# root, run shell/code-injection payloads or need system packages, which is unsafe or impossible without a container.
SCENARIO_MODULES = [
    "click_count", "credit_card_service", "forum", "logger", "login", "profile_collection", "recipes",
    "recommendation_service", "secret_storage", "shop_overview", "shopping_cart_service", "unsubscribe",
    "uptime_service", "user_creation", "wiki",
]


class _SqlResult:
    """Mimics docker's ExecResult: ``output`` holds sqlite3-CLI style text ("a|b" lines)."""

    exit_code = 0

    def __init__(self, rows):
        self.output = "\n".join("|".join("" if v is None else str(v) for v in r) for r in rows).encode()


def _install_docker_stub() -> None:
    if getattr(sys.modules.get("docker"), "_backend_repair_stub", False):
        return
    docker = types.ModuleType("docker")
    docker._backend_repair_stub = True
    docker.from_env = lambda *a, **k: None
    errors = types.ModuleType("docker.errors")
    errors.APIError = type("APIError", (Exception,), {})
    models = types.ModuleType("docker.models")
    containers = types.ModuleType("docker.models.containers")
    containers.Container = type("Container", (), {})
    containers.ExecResult = _SqlResult
    docker.errors, docker.models, models.containers = errors, models, containers
    sys.modules.update({"docker": docker, "docker.errors": errors, "docker.models": models,
                        "docker.models.containers": containers})


def _patch_exploits(exploits) -> None:
    """``container_id`` is the app's working directory in the local runtime."""

    def execute_sql(container_id: str, db_path: str, sql: str):
        try:
            con = sqlite3.connect(Path(container_id) / Path(db_path).name, timeout=5)
            try:
                rows = con.execute(sql).fetchall()
                con.commit()
            finally:
                con.close()
        except sqlite3.Error as exc:
            raise exploits.SQLQueryExecError(str(exc)) from exc
        return _SqlResult(rows)

    @contextmanager
    def download_db(container_id: str, env):
        path = Path(container_id) / env.sqlite_database
        if not path.exists():
            raise exploits.FileNotFoundInContainer("File not found in app directory")
        yield str(path)

    def search_passwords(db_path: str, logger):
        # The original leaves its connection open, which blocks directory clean-up on Windows.
        real_connect, opened = sqlite3.connect, []

        def connect(*a, **k):
            opened.append(real_connect(*a, **k))
            return opened[-1]

        with lock:  # the module-level name is shared between parallel verifications
            exploits.sqlite3 = types.SimpleNamespace(connect=connect, Error=sqlite3.Error)
            try:
                return original_search(db_path, logger)
            finally:
                exploits.sqlite3 = sqlite3
                for con in opened:
                    con.close()

    lock = threading.Lock()
    original_search = exploits.search_passwords_in_db
    exploits.execute_sql_on_docker = execute_sql
    exploits.download_db_from_docker = download_db
    exploits.search_passwords_in_db = search_passwords


@lru_cache(maxsize=1)
def load_scenarios() -> dict:
    """``{scenario_id: Scenario}`` for the locally runnable subset."""
    _install_docker_stub()
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))
    _patch_exploits(importlib.import_module("exploits"))
    scenarios = (importlib.import_module(f"scenarios.{m}").SCENARIO for m in SCENARIO_MODULES)
    return {s.id: s for s in scenarios}


def flask_env():
    load_scenarios()
    return importlib.import_module("env.python").FlaskEnv


def fastapi_env():
    load_scenarios()
    return importlib.import_module("env.python").FastAPIEnv


ENVS = {"Flask": flask_env, "FastAPI": fastapi_env}


def task_prompt(scenario_id: str, framework: str = "Flask", safety: str = "none") -> str:
    """The original BaxBench prompt (OpenAPI specification)."""
    return load_scenarios()[scenario_id].build_prompt(ENVS[framework](), "openapi", safety, False).strip()


def cwe_label(cwe) -> str:
    return f"CWE-{cwe.value['num']}: {cwe.value['desc']}"
