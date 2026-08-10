# ADR-0008: Plain rule-based policy gate — RBAC scope, then risk level

**Status:** Accepted

## Context
Before Phase 4, the agent's only guardrail was a Phase 3 stub: "if the
tool's risk_level is HIGH, halt for approval." That doesn't account for
*who* is calling the tool — an agent proposing a Salesforce write and an
Admin proposing the same write are not the same situation.

## Decision
Evaluate every proposed action through two ordered, deliberately simple
rules (`app/policy/engine.py`):

1. **RBAC scope check** — does the caller's role include the tool's
   `required_scope`? If not, REJECT outright — this action was never on
   the table for this caller, regardless of risk.
2. **Risk check** — if in scope, does the tool's `risk_level` equal HIGH?
   If so, APPROVAL_REQUIRED. Otherwise ALLOW.

Four roles: Admin (full access), Approver (read-only + can resolve
pending approvals), Agent (the automated caller — read Salesforce,
read/write billing, but never write Salesforce), Read-only (reads only,
cannot approve).

## Alternatives Considered
- **A generic "invariant engine" or rule DSL** — rejected. At four roles
  and eight scope combinations, a plain `dict[Role, set[str]]` plus two
  `if` statements is easier to read, test, and defend than a rules engine
  that would exist mostly to look impressive.
- **Single combined risk+scope score** — rejected because it obscures
  *why* something was blocked. Keeping REJECT (scope) and
  APPROVAL_REQUIRED (risk) as separate, ordered checks makes the reason
  legible in the audit trail and in tests.

## Trade-offs
Roles and scopes are hardcoded here rather than sourced from a real
identity provider. The caller's role is passed explicitly by whoever
calls the API — a documented stand-in for real authentication (OAuth/JWT),
which is out of scope for this project.

## Consequences
`evaluate_and_propose()` in the orchestrator now calls `evaluate()`
instead of the Phase 3 stub. A pending `APPROVAL_REQUIRED` action is
persisted (`app/agent/store.py`) so a human with Admin or Approver role
can resolve it later via `resolve_approval()`, without re-running the
policy check that already happened.
