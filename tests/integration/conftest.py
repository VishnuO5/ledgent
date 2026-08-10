"""
Phase 7 integration tier fixtures.

Every other test in this project talks to a fake/mock/in-memory stand-in
for external systems (fakeredis, in-memory SQLite, mocked httpx calls) —
correctly, for speed and CI reproducibility. This directory is the
deliberate exception the plan's Phase 7 section asks for
("integration tests against ... the billing service"): these fixtures
launch the REAL billing_service (and, for the full-stack test, the real
app.main FastAPI app too) as actual separate OS processes listening on
real localhost ports, and tests in this directory talk to them over a
real HTTP socket — not TestClient's in-process ASGI transport, and not
a mock.

pytest.ini marks everything under this directory `integration` (see
pyproject.toml) so the fast unit/contract/adversarial/concurrency suite
(the default `pytest` invocation) never pays the ~1s process-startup
cost these fixtures carry, while `pytest -m integration` runs this tier
specifically.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_until_healthy(url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    last_exc: Exception | None = None
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(url, timeout=1.0)
            if resp.status_code == 200:
                return
        except httpx.HTTPError as exc:
            last_exc = exc
        time.sleep(0.2)
    raise RuntimeError(f"Server at {url} never became healthy: {last_exc}")


@pytest.fixture(scope="module")
def billing_service_url() -> Iterator[str]:
    """Launches the real billing_service.main:app via a real uvicorn
    subprocess on a free port, and tears it down after the module's
    tests finish. No mocking anywhere in this fixture."""
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "billing_service.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_until_healthy(f"{base_url}/health")
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    """Launches a REAL redis-server subprocess on a free port for the
    duration of the integration module. This project's unit/adversarial/
    concurrency tests deliberately use fakeredis (documented, honest
    trade-off for a sandbox with no Redis binary — see ADR-0004/0009).
    Where a real redis-server binary is available (e.g. `apt install
    redis-server` on Linux/CI, or WSL2/Docker on Windows), the integration
    tier uses it: the whole point of this directory is exercising the real
    thing, not another layer of fake.

    Where it is NOT available on PATH (stock Windows has no redis-server
    binary at all — there is no official native Windows build), this
    fixture skips honestly with clear next steps, the same pattern
    test_salesforce_live.py already uses for missing Salesforce
    credentials, rather than surfacing a raw FileNotFoundError."""
    if shutil.which("redis-server") is None:
        pytest.skip(
            "redis-server not found on PATH — this fixture needs a real "
            "redis-server binary (not just the `redis` Python package). "
            "Linux/CI: `apt-get install redis-server` (already done by "
            ".github/workflows/ci-cd.yml). Windows has no official native "
            "build; either run this tier inside WSL2 "
            "(`sudo apt install redis-server`), or run "
            "`docker run -d -p 6379:6379 redis:7-alpine` and adapt this "
            "fixture to connect to it instead of spawning a subprocess. "
            "See docs/DEPLOYMENT.md / docs/WINDOWS.md."
        )
    port = _free_port()
    proc = subprocess.Popen(
        [
            "redis-server",
            "--port",
            str(port),
            "--daemonize",
            "no",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 10.0
    connected = False
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                connected = True
                break
        except OSError:
            time.sleep(0.1)
    if not connected:
        proc.terminate()
        raise RuntimeError("redis-server never started listening")
    try:
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def full_stack_urls(billing_service_url: str, redis_url: str) -> Iterator[dict[str, str]]:
    """Launches the real app.main:app as a second live subprocess,
    pointed at the real billing_service subprocess above via
    BILLING_SERVICE_URL, and at a real redis-server subprocess via
    REDIS_URL — the exact same env vars the app reads in production.
    Uses the sync endpoint (/v1/agent/cases/sync) so this fixture
    doesn't also need a live ARQ worker process; the async queue path
    already has its own real (fakeredis-backed) proof in
    tests/test_queue.py."""
    import os

    port = _free_port()
    env = os.environ.copy()
    env["BILLING_SERVICE_URL"] = billing_service_url
    env["REDIS_URL"] = redis_url
    env["DATABASE_URL"] = f"sqlite:///{REPO_ROOT}/.integration_test_audit.db"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_until_healthy(f"{base_url}/health")
        yield {"app": base_url, "billing": billing_service_url}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        db_file = REPO_ROOT / ".integration_test_audit.db"
        db_file.unlink(missing_ok=True)
