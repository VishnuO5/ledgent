# ADR-0021: Effect Ledger, Evidence Bundles, and Saga-Pattern Reconciliation

## Status
Accepted

## Context
Every write this project made before this batch (`billing.issue_refund`,
`salesforce.update_account`) had exactly two possible outcomes in the
code: `SUCCEEDED` or `FAILED`. That's wrong for a real distributed
system. `app/integrations/billing_client.py`'s original
`except httpx.RequestError` branch treated a timeout identically to a
connection refusal — but they are not the same thing. A connection
refused means nothing was sent; a timeout means the request may have
reached the billing service and been fully processed there, with only
the *response* lost. Retrying after a timeout can silently issue a
second refund; giving up after a timeout can silently fail to refund a
customer who was, in fact, already refunded. This is the "dual-write
problem" — a well-known, named distributed-systems failure mode, not
something invented for this project.

There was also no way to answer "what did the agent actually see, call,
and get back for this one action" beyond the plain audit-event log
(ADR-0013), which records state transitions, not the request/response
payloads or before/after system state a security or privacy reviewer
would actually ask for.

## Decision
Two new mechanisms, both sharing the existing audit database
(ADR-0013) rather than opening a second connection:

1. **Effect Ledger** (`app/ledger/store.py`, table `effect_ledger`).
   Every WRITE tool call is recorded PENDING before the call, then
   SETTLED (success), FAILED (a definite, non-ambiguous error), or
   UNKNOWN (`BillingTimeoutError` — ambiguous outcome) after. This is
   the transactional-outbox pattern generalized to a non-database side
   effect: normally an outbox tracks a DB write plus an outgoing
   message in one transaction; here there is no shared transaction with
   the billing service at all, so the ledger row IS the durable record
   of intent, independent of whether the HTTP response ever arrives.

2. **Semantic effect keys** (`app/ledger/effect_keys.py`). Idempotency
   was previously keyed on `{action.id}:{tool}` — scoped to one
   in-memory action object, not to the real-world effect. Two different
   actions proposing the same refund (e.g. the original attempt and a
   reconciliation-driven retry) looked like two unrelated transactions.
   `build_effect_key()` derives a stable key from the tool's meaningful
   arguments (`refund:sub_1001:4999`), so both the Redis idempotency
   claim (`app/agent/orchestrator.py`) and the ledger key on the same
   value for WRITE tools. READ tools keep the original action-scoped
   key — see the docstring on `_idempotency_key_for` for why a semantic
   key would be *wrong* for reads.

3. **Saga-pattern compensating reconciliation** (`app/agent/reconciler.py`).
   `AgentState` gains two states: `RECONCILIATION_NEEDED` (reached from
   `EXECUTING` on a `BillingTimeoutError`) and `RECONCILING` (a
   compensator is actively working it). `reconcile()` does NOT blindly
   retry. It re-reads the billing service's own record via the new
   `billing.list_refunds` tool first; if the effect already landed, it
   resumes to `SUCCEEDED` without a second call; only if nothing landed
   does it compensate by retrying once. A capped number of ambiguous
   sweeps (`MAX_RECONCILIATION_ATTEMPTS`) escalates to `FAILED` with an
   explicit "manual investigation required" detail rather than looping
   forever or guessing.

4. **Evidence Bundles** (`app/ledger/evidence.py`, table
   `evidence_bundles`). One row per executed write: the tool called, the
   policy decision that allowed it, before/after state where available,
   and SHA-256 hashes of the request/response. Deliberately narrow —
   this project's real policy engine and real before/after state, not
   an invented "confidence score."

5. **Lightweight per-stage tracing** (`app/ledger/tracing.py`, table
   `trace_spans`). A single correlation id (the action id, matching
   ADR-0013's existing convention) with per-stage durations. Explicitly
   NOT a claim of shipping OpenTelemetry/Tempo — see the module
   docstring.

## What This Does Not Do
- Reconciliation currently only knows how to re-check one effect type
  (`billing.issue_refund`, via `billing.list_refunds`). A different
  write tool would need its own "re-read true state" read before
  `reconcile()` could safely reason about it — `reconcile()` raises
  `ReconciliationError` rather than guessing for any other tool.
- Nothing in this batch schedules `reconcile_all()` automatically; it's
  a function a cron job or admin action calls. Wiring a scheduler is
  future (Phase 9/dashboard) work.
- Agent-identity-bound tool calls (constraining a call to a specific
  agent's granted scope) are Phase 2's work, layered on top of
  ADR-0022's identity layer, and are not part of this batch.

## Consequences
- `tests/test_reconciliation.py` proves, with real ledger state
  assertions (not mocked-away): a timeout routes to
  `RECONCILIATION_NEEDED` with an `UNKNOWN` ledger row; reconciliation
  that finds the effect already settled resumes to `SUCCEEDED` with
  `issue_refund` provably never called a second time; reconciliation
  that finds nothing landed retries exactly once; a second ambiguous
  retry stays `RECONCILIATION_NEEDED` for a later sweep; exhausting the
  attempt cap escalates to `FAILED` with an explicit detail; and a
  definite (non-timeout) failure never enters the reconciliation path
  at all.
- `tests/test_ledger.py` covers the ledger and evidence store in
  isolation.
- No change in behavior for any existing READ tool or for
  `salesforce.update_account` — evidence/ledger recording and semantic
  keys apply only where `ToolMetadata.read_or_write == WRITE`, and the
  existing full test suite (81 pre-existing tests) passes unchanged.
