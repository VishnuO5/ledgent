from __future__ import annotations

from enum import Enum


class AgentState(str, Enum):
    CREATED = "CREATED"
    CONTEXT_GATHERING = "CONTEXT_GATHERING"
    REASONING = "REASONING"
    ACTION_PROPOSED = "ACTION_PROPOSED"
    POLICY_CHECK = "POLICY_CHECK"
    REJECTED = "REJECTED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVED = "APPROVED"
    EXECUTING = "EXECUTING"
    # Phase 3 (ADR-0021): reached from EXECUTING when a tool call's
    # outcome is genuinely ambiguous -- e.g. the billing HTTP call timed
    # out and the response was lost, so it's unknown whether the
    # downstream write actually landed. This is deliberately NOT the same
    # as FAILED: FAILED means "nothing happened, safe to treat as a
    # no-op"; RECONCILIATION_NEEDED means "we don't yet know, and a
    # blind retry could double-apply a real-world effect (e.g. a second
    # refund)". See app/agent/reconciler.py.
    RECONCILIATION_NEEDED = "RECONCILIATION_NEEDED"
    # A reconciliation sweep has picked this action up and is actively
    # re-checking the downstream system's true state before deciding
    # whether to resume (mark SUCCEEDED), compensate/retry, or escalate.
    RECONCILING = "RECONCILING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


# Explicit allowed transitions, so an invalid jump (e.g. CREATED -> EXECUTING)
# fails loudly at the point it happens instead of silently corrupting the
# audit trail.
ALLOWED_TRANSITIONS: dict[AgentState, set[AgentState]] = {
    AgentState.CREATED: {AgentState.CONTEXT_GATHERING},
    AgentState.CONTEXT_GATHERING: {AgentState.REASONING, AgentState.FAILED},
    AgentState.REASONING: {AgentState.ACTION_PROPOSED, AgentState.FAILED},
    AgentState.ACTION_PROPOSED: {AgentState.POLICY_CHECK},
    AgentState.POLICY_CHECK: {
        AgentState.REJECTED,
        AgentState.APPROVAL_REQUIRED,
        AgentState.APPROVED,
    },
    AgentState.APPROVAL_REQUIRED: {AgentState.APPROVED, AgentState.REJECTED},
    AgentState.APPROVED: {AgentState.EXECUTING, AgentState.FAILED},
    AgentState.EXECUTING: {
        AgentState.SUCCEEDED,
        AgentState.FAILED,
        AgentState.RECONCILIATION_NEEDED,
    },
    AgentState.RECONCILIATION_NEEDED: {AgentState.RECONCILING},
    AgentState.RECONCILING: {
        # Compensator confirmed the effect actually landed -> resume as
        # a normal success.
        AgentState.SUCCEEDED,
        # Compensator confirmed the effect never landed and either a
        # clean retry succeeded or it was safe to mark as a true failure.
        AgentState.FAILED,
        # Still ambiguous after this sweep -- goes back to
        # RECONCILIATION_NEEDED so a later sweep can retry, up to the
        # attempt cap in app/agent/reconciler.py, at which point it is
        # escalated by moving to FAILED with an explicit
        # "manual investigation required" detail rather than looping
        # forever.
        AgentState.RECONCILIATION_NEEDED,
    },
    AgentState.REJECTED: set(),
    AgentState.SUCCEEDED: set(),
    AgentState.FAILED: set(),
}


class InvalidTransitionError(RuntimeError):
    pass


def validate_transition(current: AgentState, target: AgentState) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransitionError(f"Cannot transition from {current} to {target}")
