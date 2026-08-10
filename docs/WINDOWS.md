# Developing on Windows

Everything in this project runs on native Windows with two caveats, both
covered here. Neither affects CI (`.github/workflows/ci-cd.yml` runs on
`ubuntu-latest`) or the deployed services (both run in Linux containers via
Docker/Render) — these are purely local-dev-experience notes.

## 1. PowerShell isn't bash

Every command block in `README.md` / `docs/DEPLOYMENT.md` is written for
bash (bash's `&&` chains commands, `source` activates a venv). PowerShell
uses different syntax:

| bash | PowerShell |
|---|---|
| `source .venv/bin/activate` | `.venv\Scripts\Activate.ps1` |
| `cmd1 && cmd2` | `cmd1 ; cmd2` (doesn't stop on failure — run separately if that matters) |
| `export VAR=value` | `$env:VAR = "value"` |

The `Makefile` targets (`make ci`, `make test`, etc.) assume a Unix-like
shell and won't run under plain PowerShell/cmd.exe. Three options, in order
of least to most setup:

1. Skip `make` and run the underlying commands directly — every target in
   `Makefile` is a one- or two-line command, plain enough to run as-is in
   PowerShell (see the table above for the syntax differences).
2. Install `make` via `winget install GnuWin32.Make` or `choco install make`.
3. Use **WSL2** (Ubuntu) or **Git Bash**, where the repo's bash commands and
   `Makefile` work unmodified — this is the closest environment to what CI
   actually runs.

## 2. `redis-server` has no official native Windows build

The integration test tier's `redis_url` fixture
(`tests/integration/conftest.py`) spawns a real `redis-server` subprocess
to test the full stack against real Redis, not fakeredis. Stock Windows has
no `redis-server.exe` on PATH — there hasn't been an official native
Windows Redis build in years.

This is handled honestly, not silently: if `redis-server` isn't found on
PATH, the fixture calls `pytest.skip()` with the message below, instead of
letting a raw `FileNotFoundError` from `subprocess.Popen` surface as a
confusing test error. You'll see:

```
SKIPPED (redis-server not found on PATH — ...)
```

for the three tests in `tests/integration/test_full_stack_live.py`, while
`tests/integration/test_billing_service_live.py` (5 tests, no Redis
needed) still runs and passes normally on stock Windows.

**To actually run that tier on Windows**, pick one:

- **WSL2** (recommended): `wsl --install`, then inside the WSL Ubuntu shell:
  ```bash
  sudo apt-get update && sudo apt-get install -y redis-server
  cd /mnt/c/Users/you/Projects/ledgent
  python3 -m venv .venv && source .venv/bin/activate
  pip install -r requirements-dev.txt
  pytest -m integration tests/integration -v
  ```
- **Docker Desktop**: run a real Redis container and point the fixture at
  it instead of spawning a subprocess —
  `docker run -d -p 6379:6379 redis:7-alpine`, then adapt
  `redis_url` in `tests/integration/conftest.py` to connect to
  `redis://127.0.0.1:6379/0` rather than launching its own process
  (a small, contained change if you want it permanently; not made by
  default here since it would add a Docker-Desktop-must-be-running
  requirement to a fixture that currently only needs one binary).

Everything else — the fast 81-test tier (`pytest -v`), lint, format check,
type check, security scan, and the Docker builds — runs identically on
Windows, macOS, and Linux.
