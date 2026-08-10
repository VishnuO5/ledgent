# ADR-0015: Phase 7 Testing Strategy — Five Tiers, Not One Suite

## Status
Accepted

## Context
The project plan's Phase 7 section asks for four distinct things: unit
tests, integration tests against the Salesforce sandbox and billing
service, contract tests on MCP tool schemas, and a small real
adversarial set. Phases 0-6 already built strong unit-test coverage
(64 tests) but everything ran against mocks/fakes — no tier actually
proved the system against a real live process, no tier enforced the
`input_schema`/`output_schema` metadata the plan describes (because
that metadata didn't exist yet — see ADR-0017), and nothing tested
genuine concurrent access, only sequential double-calls standing in for
it.

## Decision
Five separate, purpose-built test tiers, each answering a different
question:

1. **Unit** (`tests/test_*.py`, pre-existing) — is each component
   correct in isolation, fast, with every external dependency mocked or
   faked? Runs in under 2 seconds, always on, every commit.
2. **Contract** (`tests/test_mcp_contracts.py`, new) — does every MCP
   tool actually honor the input/output shape its metadata claims?
3. **Adversarial** (`tests/test_adversarial.py`, new) — do the three
   specific attack/misuse cases the plan names have the exact expected
   outcome, end to end through the real orchestrator/API layer?
4. **Concurrency** (`tests/test_concurrency.py`, new) — do the
   idempotency and approval guarantees hold under genuine concurrent
   access (real threads racing on the same action), not just two
   sequential calls? This tier is what surfaced the real bug fixed in
   ADR-0016.
5. **Integration** (`tests/integration/`, new) — does the system work
   against REAL live processes: a real billing_service subprocess, a
   real redis-server subprocess (this sandbox has the binary, unlike
   the ARQ/fakeredis case in ADR-0012), and — opt-in, credential-gated
   — a real Salesforce org?

Tiers 1-4 run by default (`pytest`); tier 5 is excluded by default via
`addopts = "-m 'not integration'"` in `pyproject.toml` and run
explicitly with `pytest -m integration tests/integration`, because
spinning up subprocesses is slower and (for Salesforce specifically)
requires real credentials that must never be assumed present in CI.

## What This Deliberately Does Not Include
No load-testing claims beyond what's actually run. `tests/test_concurrency.py`
proves correctness under 25 concurrent threads on one process — a real,
measured number, stated as such — not a claim about production-scale
QPS. A genuine load test (locust, k6, thousands of RPS against a
deployed instance) is real, useful, out-of-scope work for a future
phase, and is named here rather than implied to already exist.

## Consequences
- Real, measured coverage on the default (fast) suite: **87.1%**
  statement coverage across `app/` and `billing_service/` (see
  README's Testing section for the exact command and current number —
  it will drift as the code does, so it's measured, not hardcoded, at
  release time).
- The lowest-coverage files by design are the ones the integration tier
  exists to cover instead: `app/integrations/billing_client.py` and
  `app/integrations/salesforce.py`'s real HTTP paths, and
  `app/queue/worker_settings.py` (only exercised by actually running an
  ARQ worker process, which `tests/test_queue.py` already does via the
  fakeredis-backed `arq.Worker`).
- Anyone extending this project with a new MCP tool must now also add
  an `*Input`/`*Output` pair to `app/mcp/schemas.py` (ADR-0017) — the
  contract tier will otherwise reject a tool with an empty schema.
