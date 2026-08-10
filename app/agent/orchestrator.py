"""
The agent orchestrator: receives a case, gathers context via MCP tools,
proposes one action, runs it through RBAC + risk policy, and executes it
if allowed. The Phase 3 risk-check stub is replaced here by the real
policy engine (app/policy/engine.py), which checks RBAC scope before risk
level.

evaluate_and_propose() stops at REJECTED / APPROVAL_REQUIRED / ALLOW.
execute_action() is factored out separately so a human approval
(resolve_approval()) can resume execution later without re-running the
policy check that already happened.

Phase 6 adds two things to every transition, without changing the shape
of the state machine itself: (1) an append-only row in the Postgres/
SQLite audit log (app/audit/store.py), keyed by the action id as
correlation_id, and (2) a Prometheus counter increment. Both live in
`_transition`, the single choke point every state change already passed
through -- that's why Phase 4 and Phase 5 could add RBAC and idempotency
without this file's control flow changing shape, and why Phase 6 can add
persistence and metrics the same way.

Phase 3/6 (ADR-0021) extends `execute_action` again through that same
choke point, plus one new branch in the tool-call try/except: a WRITE
tool's call now goes through the Effect Ledger (app/ledger/store.py) --
recorded PENDING before the call, SETTLED/FAILED/UNKNOWN after -- and an
ambiguous outcome (BillingTimeoutError, meaning the call may or may not
have actually landed downstream) routes to AgentState.RECONCILIATION_NEEDED
instead of a blind FAILED, so app/agent/reconciler.py's Saga-pattern
compensator can resolve it safely later. Semantic idempotency keys
(app/ledger/effect_keys.py) replace the old action-id-scoped key for
WRITE tools only -- READ tools keep the original per-action key, since
blocking a second legitimate read of the same resource would be a
regression, not a fix.

Phase 6 also wires the lightweight per-stage tracing spans
(app/ledger/tracing.py) into `run_case` and `execute_action` here --
context gathering, reasoning, and the actual tool call each get their
own recorded span under the action id as correlation id, which is what
`app.ledger.tracing.trace_store.get_waterfall(action_id)` reconstructs
into a simple timing breakdown for one action.

Phase 2 (ADR-0022) binds every tool call to the calling agent's identity
(`agent_identity_for_tool`, app/mcp/security.py) so the MCP trust-boundary
scope check runs on every `registry.call`, not just some of them.

Phase 1 (ADR-0021) fires `notification.send_receipt` as a best-effort
follow-on effect after a successful `billing.issue_refund`, proving a
single intent produces a real multi-system side effect chain (billing +
notification), not just a two-node toy.
"""

from __future__ import annotations

import logging

from app.agent.models import AgentAction, AuditEvent
from app.agent.state import AgentState, validate_transition
from app.agent.store import action_store
from app.audit.store import audit_store
from app.integrations.billing_client import BillingTimeoutError
from app.ledger.effect_keys import build_effect_key
from app.ledger.evidence import evidence_store
from app.ledger.store import ledger_store
from app.ledger.tracing import span
from app.mcp import tools as _register_tools  # noqa: F401  (import registers all tools)
from app.mcp.registry import registry
from app.mcp.security import agent_identity_for_tool
from app.mcp.types import ReadWrite
from app.observability.metrics import (
    APPROVAL_DECISIONS,
    EXECUTIONS,
    IDEMPOTENCY_BLOCKS,
    POLICY_DECISIONS,
    STATE_TRANSITIONS,
    time_case_duration,
)
from app.policy.engine import evaluate
from app.policy.rbac import can_approve
from app.policy.types import PolicyDecision, Role
from app.security.idempotency import idempotency_store
from app.security.pii import tokenize_for_session

logger = logging.getLogger(__name__)


class ApprovalError(RuntimeError):
    pass


def _transition(action: AgentAction, target: AgentState, detail: str = "") -> None:
    validate_transition(action.state, target)
    from_state = action.state
    action.audit_trail.append(
        AuditEvent(action_id=action.id, from_state=from_state, to_state=target, detail=detail)
    )
    logger.info(
        "Action %s: %s -> %s (%s)",
        action.id,
        from_state,
        target,
        detail,
        extra={
            "correlation_id": action.id,
            "action_id": action.id,
            "case_id": action.case_id,
            "from_state": from_state.value,
            "to_state": target.value,
        },
    )
    STATE_TRANSITIONS.labels(from_state=from_state.value, to_state=target.value).inc()
    audit_store.record_event(
        action_id=action.id,
        case_id=action.case_id,
        from_state=from_state,
        to_state=target,
        detail=detail,
        actor_role=action.caller_role.value if action.caller_role else None,
    )
    action.state = target


def _idempotency_key_for(action: AgentAction, is_write: bool, effect_key: str | None) -> str:
    """WRITE tools use a semantic, cross-action effect key (ADR-0021) so
    two different actions proposing the identical real-world effect
    (e.g. the same refund, retried under a new action id) correctly
    collide instead of looking like two unrelated transactions -- this
    closes the "idempotency is UUID-based only, not semantic" gap. READ
    tools keep the original action-scoped key: idempotency protection
    for a read only needs to guard against this exact action calling
    the same read twice, and a semantic key would incorrectly block two
    different actions from independently reading the same resource."""
    if is_write and effect_key is not None:
        return f"idempotency:effect:{effect_key}"
    return f"idempotency:{action.id}:{action.proposed_tool}"


def _notify_downstream_of_refund(action: AgentAction) -> None:
    """Phase 1 / ADR-0021: fires notification.send_receipt as a
    best-effort follow-on effect after a billing.issue_refund succeeds,
    so a single intent produces a real multi-system side effect (billing
    + notification) instead of touching only one downstream system.

    Deliberately scoped as best-effort, not a chained/atomic step of the
    state machine: this action has already reached its own terminal
    SUCCEEDED state, and a notification failure must not flip a
    successfully-issued refund back to FAILED. Making this genuinely
    transactional -- tracking the notification's own outcome, retrying or
    reconciling it independently, not just logging and moving on -- is
    exactly what Phase 6's Effect Ledger and Phase 3's
    RECONCILIATION_NEEDED states exist for. This function is the
    honestly-scoped Phase 1 version: it proves the second downstream
    system is real and wired in, without pretending to solve reliability
    problems that belong to later phases."""
    if action.proposed_tool != "billing.issue_refund" or action.result is None:
        return

    subscription = action.context.get("subscription", {})
    customer_email = subscription.get("customer_email")
    customer_name = subscription.get("customer_name")
    if not customer_email or not customer_name:
        logger.warning(
            "Skipping refund receipt notification for action %s: subscription "
            "context has no customer_email/customer_name",
            action.id,
            extra={"correlation_id": action.id, "action_id": action.id},
        )
        return

    try:
        registry.call(
            "notification.send_receipt",
            agent_identity=agent_identity_for_tool("notification.send_receipt"),
            subscription_id=action.proposed_args["subscription_id"],
            customer_email=customer_email,
            customer_name=customer_name,
            amount_cents=action.proposed_args["amount_cents"],
            reason=action.proposed_args["reason"],
        )
        logger.info(
            "Refund receipt notification sent for action %s",
            action.id,
            extra={"correlation_id": action.id, "action_id": action.id},
        )
    except Exception as exc:
        logger.warning(
            "Refund receipt notification failed for action %s: %s",
            action.id,
            exc,
            extra={"correlation_id": action.id, "action_id": action.id},
        )


def execute_action(action: AgentAction) -> AgentAction:
    """Runs an APPROVED action's tool call through to a terminal state.
    Shared by both the auto-approved path and the human-approval path so
    there's exactly one place that actually calls a tool.

    Guarded by TWO independent layers, not one:

    1. `action_store.lock_for(action.id)` — an in-process threading.Lock
       serializing every call for this action id. Phase 7 added this
       after `tests/test_concurrency.py` reproduced a real race: with N
       threads calling this function on the *same* shared AgentAction
       object, the loser(s) of the Redis race would call `_transition`
       reading `action.state` at the exact moment the winner had already
       mutated it out from under them, raising an unhandled
       `InvalidTransitionError` (e.g. FAILED -> FAILED, or FAILED ->
       EXECUTING) instead of failing cleanly. See ADR-0016.
    2. The atomic Redis idempotency claim (ADR-0009) — this is what
       actually prevents a double refund reaching the billing service,
       including across separate processes, which a threading.Lock alone
       cannot do.

    The lock closes the in-process bookkeeping race; the Redis claim
    closes the cross-process business-effect race. Neither replaces the
    other.

    Phase 3/6 (ADR-0021) adds a third outcome alongside SUCCEEDED/FAILED:
    an ambiguous tool-call outcome (BillingTimeoutError) now lands in
    RECONCILIATION_NEEDED, with the attempt recorded UNKNOWN in the
    Effect Ledger, rather than being forced into a definite FAILED that
    could mask an effect that actually landed downstream.

    Phase 2 (ADR-0022) binds the tool call to the calling agent's
    identity, derived from the tool's namespace (`agent_identity_for_tool`)
    -- the MCP registry rejects the call before it ever reaches the
    handler if that identity isn't granted the tool's required scope."""
    with action_store.lock_for(action.id):
        if action.state in (AgentState.SUCCEEDED, AgentState.FAILED):
            # Idempotent short-circuit: another thread already drove this
            # exact action to a terminal state while we were waiting for
            # the lock. Re-attempting a transition here would be invalid
            # (terminal states have no allowed transitions) and is also
            # unnecessary — the caller gets back the real, already-final
            # result instead of an error.
            return action

        tool = registry.get(action.proposed_tool) if action.proposed_tool else None
        is_write = tool is not None and tool.metadata.read_or_write == ReadWrite.WRITE
        effect_key = (
            build_effect_key(action.proposed_tool, action.proposed_args)
            if is_write and action.proposed_tool
            else None
        )

        idem_key = _idempotency_key_for(action, is_write, effect_key)
        if not idempotency_store.acquire(idem_key, ttl_seconds=3600):
            logger.warning(
                "Duplicate execution attempt blocked for action %s",
                action.id,
                extra={"correlation_id": action.id, "action_id": action.id},
            )
            IDEMPOTENCY_BLOCKS.inc()
            _transition(
                action, AgentState.FAILED, "duplicate execution blocked by idempotency check"
            )
            action_store.save(action)
            return action

        _transition(action, AgentState.EXECUTING, f"calling {action.proposed_tool}")
        if action.proposed_tool is None:
            # Defensive, not decorative: reaching EXECUTING without a
            # proposed tool would be an orchestrator bug, and the fail-closed
            # design goal (#6) means we land in FAILED rather than let a
            # `None` slip into registry.call() and raise something less
            # legible. mypy flagged this Optional gap; this is the fix, not
            # a suppression.
            _transition(action, AgentState.FAILED, "no proposed tool at execution time")
            action_store.save(action)
            return action

        if is_write and effect_key is not None:
            ledger_store.record_intent(
                action_id=action.id,
                effect_key=effect_key,
                tool_name=action.proposed_tool,
                request_payload=action.proposed_args,
            )

        try:
            with span(action.id, f"tool_call:{action.proposed_tool}"):
                result = registry.call(
                    action.proposed_tool,
                    agent_identity=agent_identity_for_tool(action.proposed_tool),
                    **action.proposed_args,
                )
        except BillingTimeoutError as exc:
            # Ambiguous: the write may have landed downstream even though
            # this call didn't get a response. NOT a definite failure --
            # see app/agent/reconciler.py, which is what resolves this.
            if is_write and effect_key is not None:
                ledger_store.mark_unknown(
                    action_id=action.id, effect_key=effect_key, error=str(exc)
                )
                evidence_store.record(
                    action_id=action.id,
                    tool_name=action.proposed_tool,
                    policy_decision=action.decision_reason,
                    before_state=action.context.get("subscription"),
                    after_state=None,
                    request_payload=action.proposed_args,
                    response_payload=None,
                )
            _transition(
                action,
                AgentState.RECONCILIATION_NEEDED,
                f"ambiguous outcome, pending reconciliation: {exc}",
            )
            EXECUTIONS.labels(tool_name=action.proposed_tool, outcome="RECONCILIATION_NEEDED").inc()
            action_store.save(action)
            return action
        except Exception as exc:
            if is_write and effect_key is not None:
                ledger_store.mark_failed(action_id=action.id, effect_key=effect_key, error=str(exc))
            _transition(action, AgentState.FAILED, f"execution failed: {exc}")
            EXECUTIONS.labels(tool_name=action.proposed_tool or "unknown", outcome="FAILED").inc()
            action_store.save(action)
            return action

        action.result = result
        if is_write and effect_key is not None:
            ledger_store.mark_settled(
                action_id=action.id, effect_key=effect_key, response_payload=result
            )
            evidence_store.record(
                action_id=action.id,
                tool_name=action.proposed_tool,
                policy_decision=action.decision_reason,
                before_state=action.context.get("subscription"),
                after_state=result,
                request_payload=action.proposed_args,
                response_payload=result,
            )
        _transition(action, AgentState.SUCCEEDED, "tool call completed")
        EXECUTIONS.labels(tool_name=action.proposed_tool, outcome="SUCCEEDED").inc()
        action_store.save(action)
        _notify_downstream_of_refund(action)
        return action


def evaluate_and_propose(
    action: AgentAction, tool_name: str, tool_args: dict, caller_role: Role
) -> AgentAction:
    action.proposed_tool = tool_name
    action.proposed_args = tool_args
    action.caller_role = caller_role
    _transition(
        action, AgentState.ACTION_PROPOSED, f"proposing {tool_name} as role={caller_role.value}"
    )
    _transition(action, AgentState.POLICY_CHECK, "evaluating RBAC scope + risk level")

    tool = registry.get(tool_name)
    result = evaluate(tool.metadata, caller_role)
    action.decision_reason = result.reason
    POLICY_DECISIONS.labels(decision=result.decision.value).inc()

    if result.decision == PolicyDecision.REJECT:
        _transition(action, AgentState.REJECTED, result.reason)
        action_store.save(action)
        return action

    if result.decision == PolicyDecision.APPROVAL_REQUIRED:
        _transition(action, AgentState.APPROVAL_REQUIRED, result.reason)
        action_store.save(action)
        return action

    _transition(action, AgentState.APPROVED, result.reason)
    return execute_action(action)


def resolve_approval(action_id: str, approve: bool, resolver_role: Role) -> AgentAction:
    """Called when a human (Admin or Approver role) approves or rejects a
    pending action. HMAC verification of the approval callback and
    idempotent replay protection belong to Phase 5 — this is the plain
    RBAC-gated version: only Admin/Approver roles may resolve, checked
    against the same RBAC table the policy engine uses.

    Phase 7: the APPROVAL_REQUIRED -> APPROVED/REJECTED transition below
    is guarded by the same per-action lock as `execute_action` (ADR-0016)
    — a doubly-clicked "Approve" button (two concurrent, both validly
    signed, requests racing on the same action id) must not let both
    calls past the `state != APPROVAL_REQUIRED` check before either has
    written its transition."""
    with action_store.lock_for(action_id):
        action = action_store.get(action_id)
        if action is None:
            raise KeyError(f"No such action: {action_id}")

        if action.state != AgentState.APPROVAL_REQUIRED:
            raise ApprovalError(
                f"Action {action_id} is not awaiting approval (state={action.state.value})"
            )

        if not can_approve(resolver_role):
            raise ApprovalError(
                f"Role '{resolver_role.value}' is not permitted to resolve approvals"
            )

        if approve:
            APPROVAL_DECISIONS.labels(resolution="approved").inc()
            _transition(action, AgentState.APPROVED, f"approved by role={resolver_role.value}")
        else:
            APPROVAL_DECISIONS.labels(resolution="rejected").inc()
            _transition(action, AgentState.REJECTED, f"rejected by role={resolver_role.value}")
            action_store.save(action)
            return action

    # execute_action acquires the same lock itself, so it must run outside
    # the `with` block above — re-entering a non-reentrant threading.Lock
    # on the same thread would deadlock.
    return execute_action(action)


def run_case(
    case_id: str,
    subscription_id: str,
    caller_role: Role = Role.AGENT,
    action_id: str | None = None,
) -> AgentAction:
    """
    Minimal end-to-end flow: given a case tied to a subscription, gather
    billing context, propose a refund if the subscription is cancelled,
    then run that proposal through the real policy engine.

    `action_id`, added in Phase 6, lets a caller pre-generate the id
    before this function ever runs -- specifically, the async API path
    (POST /v1/agent/cases) generates the id, saves a CREATED placeholder
    synchronously so GET /v1/agent/cases/{id} returns something
    immediately, then hands this same id to the ARQ job that actually
    calls run_case(). Without this, the client would have no id to poll
    with until after the (potentially slow) case finished.
    """
    action = (
        AgentAction(case_id=case_id, id=action_id) if action_id else AgentAction(case_id=case_id)
    )
    with time_case_duration():
        with span(action.id, "context_gathering"):
            _transition(action, AgentState.CONTEXT_GATHERING, "fetching subscription context")

            try:
                subscription = registry.call(
                    "billing.get_subscription",
                    agent_identity=agent_identity_for_tool("billing.get_subscription"),
                    subscription_id=subscription_id,
                )
            except Exception as exc:
                _transition(action, AgentState.FAILED, f"context gathering failed: {exc}")
                action_store.save(action)
                return action

            action.context["subscription"] = subscription
            # Tokenize before anything downstream treats this as LLM-bound context
            # (Phase 3's reasoning step is still rule-based, not a real LLM call —
            # but this is the correct point in the flow to redact PII regardless
            # of what the reasoning step turns into later, per ADR-0011).
            action.llm_context = tokenize_for_session(action.id, action.context)

        with span(action.id, "reasoning"):
            _transition(action, AgentState.REASONING, "evaluating case against subscription state")

            if subscription["status"] != "CANCELLED":
                _transition(
                    action, AgentState.FAILED, "no action needed: subscription is not cancelled"
                )
                action_store.save(action)
                return action

        with span(action.id, "proposal_and_policy_and_execution"):
            return evaluate_and_propose(
                action,
                tool_name="billing.issue_refund",
                tool_args={
                    "subscription_id": subscription_id,
                    "amount_cents": subscription["amount_cents"],
                    "reason": "Refund proposed by agent for cancelled subscription",
                },
                caller_role=caller_role,
            )
