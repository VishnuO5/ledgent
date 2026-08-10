# ADR-0024: notification_service — the second downstream system

**Status:** Accepted

## Context
Through Phase 8 the project only ever wrote to one real downstream system
per intent: `billing_service`. The plan's own review of the build flagged
this directly — "a two-node toy" — and asked for a second, genuinely
separate downstream system so a single agent-issued intent could produce a
real multi-system side effect, not just a single write dressed up as
"integration."

The two candidates named were an entitlements service or a notification
service. Notification was chosen because it's the natural, low-risk
follow-on to a refund (a customer expects a receipt), which means it can be
wired into the existing `run_case` → `evaluate_and_propose` →
`execute_action` flow without inventing a new business scenario — it's an
honest extension of the refund flow that already exists, not a bolted-on
second demo.

## Decision
Add `notification_service/` as a **separate deployable FastAPI service**,
following the exact same shape `billing_service/` already established:

- `notification_service/models.py` — `SendReceiptRequest` / `SendReceiptResult`
  Pydantic models, same style as `billing_service/models.py`.
- `notification_service/store.py` — in-memory store recording a real
  notification row per send (id, channel, status, timestamp), not a stub
  that always returns 200 with nothing behind it.
- `notification_service/main.py` — `POST /notifications/receipt`,
  `GET /notifications/{subscription_id}`, `GET /health`.
- `app/integrations/notification_client.py` — the gateway talks to it over
  real HTTP, exactly how `billing_client.py` talks to `billing_service`,
  for the same reason: importing the service module directly would quietly
  turn a "real second system" back into an internal function call.
- `app/mcp/tools.py` registers `notification.send_receipt` as a real MCP
  tool with its own risk level (LOW), scope (`notification:write`), and
  JSON Schema contract (`app/mcp/schemas.py`), enforced by the registry the
  same way every other tool already is.
- `app/policy/rbac.py` grants `notification:write` to `Role.AGENT` alongside
  `billing:write` — sending a receipt carries none of the system-of-record
  risk a Salesforce write does, so it doesn't need the same
  withheld-from-agent treatment `salesforce:write` gets.
- `app/agent/orchestrator.py` calls `notification.send_receipt` as a
  **best-effort follow-on effect** immediately after a `billing.issue_refund`
  action reaches its own terminal `SUCCEEDED` state (see
  `_notify_downstream_of_refund`), using the customer contact details
  already present in `action.context["subscription"]` from the earlier
  `billing.get_subscription` read.
- New deployable image: `docker/Dockerfile.notification` +
  `docker/requirements-notification.txt`, mirroring
  `docker/Dockerfile.billing` exactly (multi-stage, non-root, own minimal
  lockfile, own health check).

## A scope boundary, stated plainly
This ADR deliberately does **not** make the refund → notification chain
transactional or reconciled. If the refund succeeds and the notification
call fails, the refund action still ends in `SUCCEEDED` — the notification
failure is logged and swallowed, not retried, not tracked as its own
pending effect. That's a real, known gap, and it's left open on purpose:
tracking a follow-on effect's own outcome independently, retrying it, or
reconciling a divergence is exactly what Phase 6's Effect Ledger and Phase
3's `RECONCILIATION_NEEDED` state exist to solve generally, for every
tool call, not just this one. Building a one-off transactional wrapper
here would either be thrown away when Phase 3/6 land, or quietly become a
second, inconsistent reliability mechanism alongside them. Phase 1's job
is to prove the second system is real and wired into the actual flow, not
to pre-solve a problem two phases will solve properly.

## Consequences
- A single refund intent now produces two real downstream writes
  (`billing.issue_refund`, `notification.send_receipt`), each independently
  visible in the audit trail via `EXECUTIONS` metrics and orchestrator logs.
- `tests/test_notification_service.py` covers the service in isolation
  (same shape as `tests/test_billing_service.py`);
  `tests/test_notification_integration.py` exercises the real chained flow
  through `execute_action` with only the HTTP boundary mocked, including
  the failure-does-not-fail-the-refund and missing-contact-details cases.
- `render.yaml` and `Makefile` gain a third service, following the same
  pattern as the billing service already there.

## Alternatives Considered
- **Entitlements service instead of notification** — rejected for now;
  entitlements naturally implies a more complex state model (grants,
  revocations, expiry) that would pull in scope beyond "prove a second
  system is real," where notification's fire-and-record shape stays small.
  Not ruled out as a future third system.
- **Make the refund → notification chain fully transactional now** —
  rejected; see "A scope boundary, stated plainly" above. This is Phase
  3/6's job, not Phase 1's.
- **Call notification_service directly from the MCP tool handler for
  billing.issue_refund, skipping a second tool call** — rejected; that
  would hide a real second system-of-record write inside another tool's
  handler, making it invisible to the registry, the policy gate, and the
  audit trail as its own action. A separate registered tool keeps every
  write individually policy-checked, schema-validated, and logged.
