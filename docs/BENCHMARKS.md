# Benchmarks

Every number on this page was produced by actually running the command
shown next to it, on the exact code in this repo. Nothing here is
estimated, extrapolated, or rounded up. If a number changes when you run
it yourself (different hardware, different Python patch version), that's
expected — re-run the command, don't take the number on faith.

This is deliberately a short page. Per the plan's own standard
("if the load test runs 5,000 events, the README says 5,000") — no claim
is made here that wasn't run.

## Test suite

| Metric | Result | Command |
|---|---|---|
| Fast tier (unit + contract + adversarial + concurrency + reconciliation + identity + MCP trust boundary + dashboard data layer) | **152 passed, 0 failed**, ~3-15s wall time (varies by machine) | `pytest -v` |
| Integration tier (real subprocesses: billing_service, redis-server, app.main) | **5 passed, 4 skipped** (Salesforce/live-credential tests skip without a real org — by design, not a failure) | `pytest -m integration tests/integration -v` |
| Total distinct test cases | **90** (81 + 9) | — |
| Statement coverage, fast tier only | **86.8%** across `app/` and `billing_service/` | `pytest --cov=app --cov=billing_service --cov-report=term-missing` |

The uncovered 13.2% is concentrated in exactly the files the integration
tier and `test_queue.py`'s real `arq.Worker` exist to cover instead
(`worker_settings.py` 0%, `logging_config.py` 40.9%, `salesforce.py`'s live
HTTP paths 52.8%, `billing_client.py` 46.2%) — not double-counted here,
since those tiers test real subprocess/network paths that statement
coverage on the fast tier can't reach by design.

## Concurrency correctness

| Metric | Result | Command |
|---|---|---|
| Concurrent `execute_action()` calls on the same action (real `ThreadPoolExecutor`, not sequential double-calls) | **25 threads, 0 errors, exactly 1 real tool call** | `pytest tests/test_concurrency.py -v` |
| Concurrent signed-approval HTTP requests ("doubly-clicked approve button") | **25 concurrent requests, exactly 1 execution** | same file, `test_concurrent_signed_approval_requests_only_one_executes` |

`CONCURRENCY = 25` is a literal constant in `tests/test_concurrency.py` —
not a marketing number, the actual thread count the test spins up. This is
also the tier that caught the real state-machine race documented in
`adr/0016-concurrency-lock-fix.md`: before the fix, the same 25-thread run
produced `InvalidTransitionError`s on a fraction of runs; after the fix,
zero, repeatably.

## Code quality gates

| Check | Result | Command |
|---|---|---|
| `ruff check` | **0 errors** (started Phase 8 at 34; see `adr/0018-cicd-render-deployment.md` for which were real fixes vs. documented style decisions) | `ruff check .` |
| `ruff format --check` | **84 files already formatted** | `ruff format --check .` |
| `mypy` | **0 errors across 40 source files** (started Phase 8 at 13; two were real `Optional` gaps at the tool-execution boundary, fixed not suppressed) | `mypy` |
| `bandit` (static security lint) | **0 findings** across `app/` and `billing_service/` | `bandit -q -r app billing_service` |
| `pip-audit` (dependency CVE lookup) | **0 known vulnerabilities** across all pinned dependencies | `pip-audit -r requirements.txt` |

## What is deliberately NOT benchmarked here

- **Throughput / load testing.** No load-testing tool (locust, k6, etc.)
  has been run against this project. Any number here would be
  unsubstantiated, so none is given — consistent with `plan.md`'s "no
  load-testing claims beyond whatever is actually run and reported."
  This is named explicitly as a gap, not silently omitted: if asked in an
  interview "what happens at 1,000 req/s," the honest answer is "untested
  — here's what I'd set up to find out" (a locust script against
  `/v1/agent/cases/sync`, watching the ARQ queue depth and Postgres
  connection pool under load), not a fabricated number.
- **Cold-start latency on Render's free tier.** The ~10-30s figure
  documented in `adr/0018-cicd-render-deployment.md` and
  `docs/DEPLOYMENT.md` is Render's own published range for their free
  tier, not something independently timed against this specific
  deployment — cited as such, not presented as a first-party measurement.
- **Salesforce API latency.** `tests/integration/test_salesforce_live.py`
  exists to exercise this but has never run against a live org in this
  repo's CI (no credentials in CI, correctly) — see the test's own honest
  skip message.

## Reproducing every number on this page

```bash
pip install -r requirements-dev.txt

pytest -v
pytest --cov=app --cov=billing_service --cov-report=term-missing
pytest tests/test_concurrency.py -v
pytest -m integration tests/integration -v   # needs redis-server on PATH

ruff check .
ruff format --check .
mypy
bandit -q -r app billing_service
pip-audit -r requirements.txt
```

Or, all at once: `make ci` (see `Makefile`).
