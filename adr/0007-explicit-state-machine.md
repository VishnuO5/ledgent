# ADR-0007: Explicit allowed-transition table for the agent state machine

**Status:** Accepted

## Context
The agent moves through a sequence of states (CREATED, CONTEXT_GATHERING,
REASONING, ACTION_PROPOSED, POLICY_CHECK, APPROVAL_REQUIRED, APPROVED,
EXECUTING, SUCCEEDED, FAILED, REJECTED). An invalid jump — e.g. going
straight from CREATED to EXECUTING — should fail loudly rather than
silently corrupting the audit trail.

## Decision
Represent allowed transitions as an explicit dict of
`AgentState -> set[AgentState]` (`app/agent/state.py`) and validate every
transition against it before it's recorded, raising
`InvalidTransitionError` on an invalid jump.

## Alternatives Considered
- **Implicit transitions** (just set `action.state = new_state` wherever
  needed) — the simplest option, but gives no protection against a future
  code change accidentally skipping a required step (e.g. executing
  without a policy check).
- **A full state-machine library** (e.g. `transitions`) — adds a dependency
  for something a plain dict and one validation function already handle
  cleanly at this project's scale.

## Trade-offs
Adding a new state later requires updating the transition table in one
place, which is a minor but real maintenance cost.

## Consequences
Every state transition in the codebase goes through `_transition()` in
`app/agent/orchestrator.py`, which both validates the jump and appends an
`AuditEvent` — so the audit trail and the state machine's correctness are
enforced by the same code path, not two separate ones that could drift.
