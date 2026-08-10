"""
Plain rule evaluation: scope check, then risk check. These are exactly the
two rules named in the project plan for Phase 4 — no hidden scoring, no
"invariant engine," just two ordered checks that are easy to read and
easy to defend in an interview.
"""

from __future__ import annotations

from app.mcp.types import RiskLevel, ToolMetadata
from app.policy.rbac import has_scope
from app.policy.types import PolicyDecision, PolicyResult, Role


def evaluate(tool: ToolMetadata, caller_role: Role) -> PolicyResult:
    if not has_scope(caller_role, tool.required_scope):
        return PolicyResult(
            decision=PolicyDecision.REJECT,
            reason=f"Role '{caller_role.value}' lacks required scope '{tool.required_scope}'",
        )

    if tool.risk_level == RiskLevel.HIGH:
        return PolicyResult(
            decision=PolicyDecision.APPROVAL_REQUIRED,
            reason=f"Tool '{tool.name}' is risk_level=HIGH and requires human approval",
        )

    return PolicyResult(
        decision=PolicyDecision.ALLOW,
        reason=(
            f"Role '{caller_role.value}' has scope '{tool.required_scope}'; "
            f"risk_level={tool.risk_level.value}"
        ),
    )
