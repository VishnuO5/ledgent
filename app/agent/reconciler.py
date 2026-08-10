"""
Phase 3 — Compensating Reconciliation (Saga pattern, ADR-0021).

This is the module that answers "what happens if the billing service
times out mid-write": app/agent/orchestrator.py's execute_action()
routes an ambiguous outcome (BillingTimeoutError) into
AgentState.RECONCILIATION_NEEDED and records the attempt as UNKNOWN in
the Effect Ledger (app/ledger/store.py) instead of guessing. This module
is the compensator that resolves that ambiguity — not by blindly
retrying (which could double-apply a real effect) and not by blindly
giving up (which could silently drop a refund the customer is owed), but
by re-checking the actual downstream state first, exactly as a Saga
pattern's compensating transaction is supposed to.

Decision logic for `reconcile()`, given one RECONCILIATION_NEEDED action:

1. Re-read the billing service's own record via `billing.list_refunds`
   for the subscription (a "get_refund_status" read).
2. If a refund matching this effect's amount already exists there ->
   the original write DID land; the response was merely lost. Resume:
   mark the ledger RECONCILED (with the response found on re-check),
   move the action to SUCCEEDED. No second refund is ever issued in
   this branch.
3. If no matching refund exists -> the write never landed. It is now
   safe to compensate by retrying exactly once. If the retry succeeds,
   ledger RECONCILED + action SUCCEEDED. If the retry ALSO times out,
   go back to RECONCILIATION_NEEDED for a later sweep (attempt count on
   the ledger row increments either way, since execute_action's
   record_intent() is the thing that increments it).
4. If re-checking itself fails (billing service unreachable) or the
   attempt cap is exceeded -> escalate: ledger ESCALATED, action FAILED
   with an explicit "manual investigation required" detail. This is a
   deliberately conservative choice over looping forever or guessing.

`reconcile_all()` sweeps every action currently in
AgentState.RECONCILIATION_NEEDED — this is what a scheduled job (cron,
or a manual admin action) calls; nothing here assumes a specific
scheduler.
"""

from __future__ import annotations

import logging

from app.agent.models import AgentAction
from app.agent.orchestrator import _transition  # single choke point; see orchestrator.py docstring
from app.agent.state import AgentState
from app.agent.store import action_store
from app.ledger.effect_keys import build_effect_key
from app.ledger.evidence import evidence_store
from app.ledger.store import ledger_store
from app.mcp.registry import registry
from app.observability.metrics import RECONCILIATION_EVENTS

logger = logging.getLogger(__name__)

MAX_RECONCILIATION_ATTEMPTS = 3


class ReconciliationError(RuntimeError):
    pass


def reconcile(action_id: str) -> AgentAction:
    with action_store.lock_for(action_id):
        action = action_store.get(action_id)
        if action is None:
            raise KeyError(f"No such action: {action_id}")
        if action.state != AgentState.RECONCILIATION_NEEDED:
            raise ReconciliationError(
                f"Action {action_id} is not awaiting reconciliation (state={action.state.value})"
            )
        if action.proposed_tool != "billing.issue_refund":
            # Scoped honestly: the compensator currently knows how to
            # re-check exactly one real-world effect (a billing refund),
            # because that's the one this project has a genuine
            # "re-read the true state" read (billing.list_refunds) for.
            # A different write tool would need its own re-check read
            # before this function could safely reason about it.
            raise ReconciliationError(
                f"No reconciliation strategy for tool '{action.proposed_tool}'"
            )

        effect_key = build_effect_key(action.proposed_tool, action.proposed_args)
        ledger_row = ledger_store.get_latest(effect_key)
        attempt = ledger_row["attempt"] if ledger_row else 1

        _transition(action, AgentState.RECONCILING, "compensator re-checking downstream state")
        ledger_store.mark_reconciling(action_id=action.id, effect_key=effect_key)
        action_store.save(action)

    # The actual re-check is I/O and must happen outside the per-action
    # lock, for the same reason execute_action() releases it before its
    # own tool call: threading.Lock is not reentrant, and a slow HTTP
    # call has no business holding a lock nothing else needs to contend
    # for during that time.
    subscription_id = action.proposed_args.get("subscription_id")
    expected_amount = action.proposed_args.get("amount_cents")

    try:
        listing = registry.call("billing.list_refunds", subscription_id=subscription_id)
    except Exception as exc:
        return _escalate(action, effect_key, f"could not re-check billing state: {exc}")

    matching_refund = next(
        (r for r in listing.get("refunds", []) if r.get("amount_cents") == expected_amount),
        None,
    )

    if matching_refund is not None:
        RECONCILIATION_EVENTS.labels(outcome="resumed_already_settled").inc()
        return _resolve(
            action,
            effect_key,
            target_state=AgentState.SUCCEEDED,
            detail=(
                f"reconciliation confirmed the refund had already landed "
                f"(refund_id={matching_refund.get('refund_id')}); resumed without retrying"
            ),
            response_payload=matching_refund,
        )

    if attempt >= MAX_RECONCILIATION_ATTEMPTS:
        RECONCILIATION_EVENTS.labels(outcome="escalated").inc()
        return _escalate(
            action,
            effect_key,
            f"reconciliation exhausted after {attempt} attempts with no confirmed outcome; "
            "manual investigation required",
        )

    # Nothing landed -> safe to compensate by retrying exactly once.
    from app.integrations.billing_client import BillingTimeoutError  # local: avoid import cycle

    with action_store.lock_for(action_id):
        ledger_store.record_intent(
            action_id=action.id,
            effect_key=effect_key,
            tool_name=action.proposed_tool,
            request_payload=action.proposed_args,
        )
        action_store.save(action)

    try:
        result = registry.call(action.proposed_tool, **action.proposed_args)
    except BillingTimeoutError as exc:
        RECONCILIATION_EVENTS.labels(outcome="still_ambiguous").inc()
        ledger_store.mark_unknown(action_id=action.id, effect_key=effect_key, error=str(exc))
        with action_store.lock_for(action_id):
            _transition(
                action,
                AgentState.RECONCILIATION_NEEDED,
                f"retry also timed out ({exc}); deferred to a later sweep",
            )
            action_store.save(action)
        return action
    except Exception as exc:
        RECONCILIATION_EVENTS.labels(outcome="compensated_failed").inc()
        return _resolve(
            action,
            effect_key,
            target_state=AgentState.FAILED,
            detail=f"compensating retry failed cleanly: {exc}",
        )

    RECONCILIATION_EVENTS.labels(outcome="compensated_succeeded").inc()
    return _resolve(
        action,
        effect_key,
        target_state=AgentState.SUCCEEDED,
        detail="compensating retry succeeded after confirming nothing had landed",
        response_payload=result,
    )


def reconcile_all() -> list[AgentAction]:
    """Sweeps every action currently in RECONCILIATION_NEEDED. Intended
    to be called by a scheduled job; also directly callable for tests
    and manual/admin use."""
    resolved = []
    for row in ledger_store.list_unresolved():
        action = action_store.get(row["action_id"])
        if action is None or action.state != AgentState.RECONCILIATION_NEEDED:
            continue
        resolved.append(reconcile(action.id))
    return resolved


def _resolve(
    action: AgentAction,
    effect_key: str,
    *,
    target_state: AgentState,
    detail: str,
    response_payload: dict | None = None,
) -> AgentAction:
    with action_store.lock_for(action.id):
        ledger_store.mark_reconciled(
            action_id=action.id,
            effect_key=effect_key,
            resolution_detail=detail,
            response_payload=response_payload,
        )
        if response_payload is not None:
            action.result = response_payload
        _transition(action, target_state, detail)
        action_store.save(action)
    evidence_store.record(
        action_id=action.id,
        tool_name=action.proposed_tool or "unknown",
        policy_decision=action.decision_reason,
        before_state=action.context.get("subscription"),
        after_state=response_payload,
        request_payload=action.proposed_args,
        response_payload=response_payload,
    )
    logger.info(
        "Reconciliation resolved for action %s: %s",
        action.id,
        detail,
        extra={"correlation_id": action.id, "action_id": action.id},
    )
    return action


def _escalate(action: AgentAction, effect_key: str, detail: str) -> AgentAction:
    with action_store.lock_for(action.id):
        ledger_store.mark_escalated(
            action_id=action.id, effect_key=effect_key, resolution_detail=detail
        )
        _transition(action, AgentState.FAILED, detail)
        action_store.save(action)
    logger.warning(
        "Reconciliation escalated for action %s: %s",
        action.id,
        detail,
        extra={"correlation_id": action.id, "action_id": action.id},
    )
    return action
