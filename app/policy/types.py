from __future__ import annotations

from enum import Enum

from pydantic import BaseModel


class Role(str, Enum):
    """
    Caller roles for RBAC. There's no identity provider wired up yet — the
    caller's role is passed explicitly by whoever calls the API. That's a
    documented stand-in for real authentication, which belongs at
    deployment time (OAuth/JWT), not as part of this project's scope.
    """

    ADMIN = "admin"
    APPROVER = "approver"
    AGENT = "agent"
    READ_ONLY = "read_only"


class PolicyDecision(str, Enum):
    ALLOW = "ALLOW"
    REJECT = "REJECT"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"


class PolicyResult(BaseModel):
    decision: PolicyDecision
    reason: str
