"""
Plain role -> granted-scope mapping. No invented "invariant engine" here —
deliberately simple rule evaluation, documented as such (see ADR-0008).
"""

from __future__ import annotations

from app.policy.types import Role

ROLE_SCOPES: dict[Role, set[str]] = {
    Role.ADMIN: {
        "salesforce:read",
        "salesforce:write",
        "billing:read",
        "billing:write",
        "notification:write",
    },
    # The agent itself is never granted salesforce:write — it can read
    # Salesforce and read/write billing, but any Salesforce write attempt
    # is a flat scope rejection, not something that reaches the risk check
    # at all. That's a deliberate, testable distinction from the
    # risk-based APPROVAL_REQUIRED path.
    #
    # Phase 1 (ADR-0021): notification:write is granted to the agent
    # alongside billing:write — sending a refund receipt is the natural
    # follow-on to an agent-issued refund, and it carries none of the
    # system-of-record risk salesforce:write does, so it doesn't need the
    # same withheld-from-agent treatment.
    Role.AGENT: {"salesforce:read", "billing:read", "billing:write", "notification:write"},
    Role.APPROVER: {"salesforce:read", "billing:read"},
    Role.READ_ONLY: {"salesforce:read", "billing:read"},
}

# Only these roles may resolve a pending human approval.
APPROVER_ROLES: set[Role] = {Role.ADMIN, Role.APPROVER}


def has_scope(role: Role, required_scope: str) -> bool:
    return required_scope in ROLE_SCOPES.get(role, set())


def can_approve(role: Role) -> bool:
    return role in APPROVER_ROLES
