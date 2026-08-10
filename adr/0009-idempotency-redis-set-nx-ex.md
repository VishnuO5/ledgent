# ADR-0009: Atomic Redis SET NX EX for execution idempotency

**Status:** Accepted

## Context
An approval callback (or any webhook) can be delivered more than once —
network retries, a duplicated Slack button click, a client that times out
and retries. If that callback triggers `execute_action`, a naive
"check state, then act" sequence has a real race window: two requests can
both read "not yet executed" before either one writes "executed," and both
proceed to call the tool. For `billing.issue_refund`, that means a real
duplicate refund.

## Decision
Before any tool call in `execute_action`, atomically claim a Redis key
scoped to the action and tool (`idempotency:{action_id}:{tool_name}`)
using a single `SET key value NX EX ttl` command. `NX` means "only set if
it doesn't already exist"; the atomicity of doing that in one command,
not a separate GET-then-SET, is what closes the race window a
check-then-write can't.

If the claim fails (key already exists), the action is transitioned to
`FAILED` with an explicit "duplicate execution blocked" reason instead of
calling the tool again.

## Alternatives Considered
- **In-memory state check only** (what Phase 3/4 had) — insufficient on
  its own: FastAPI runs sync route handlers in a thread pool, so two
  concurrent requests can genuinely race on the same in-memory object.
- **Postgres row lock / unique constraint** — the eventual real answer
  once Phase 6 adds persistence, but Redis is already a project
  dependency (ADR-0004) and gives the same atomicity guarantee today
  without waiting on that phase.

## Trade-offs
The idempotency key's TTL (1 hour) means a claim expires and a truly
delayed retry after that window could theoretically execute again. That's
an accepted trade-off for this project's scope, documented rather than
hidden — a production system would tune the TTL to the realistic maximum
retry window for its webhook source.

## Consequences
`tests/test_security.py` tests the Redis claim mechanism directly.
`tests/test_agent_orchestrator.py::test_idempotency_check_blocks_second_execution_even_if_state_guard_bypassed`
proves the guarantee holds even when the state-machine guard is
bypassed — the two protections are independent, not redundant.
