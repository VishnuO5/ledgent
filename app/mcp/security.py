"""
Phase 2 / ADR-0022: the MCP trust boundary.

This module is the response to the 2026 MCP tool-poisoning disclosures:
tool descriptions/schemas get reviewed once, at connect-time, but tool
*responses* go straight into agent context with no equivalent runtime
check. That unguarded channel is what gets abused — a compromised or
malicious tool response can carry embedded imperative instructions that
an LLM downstream treats as trusted input.

Three independent defenses live here, matching the three named in the
plan:

1. Schema pinning (`pin_schema_hash` / `verify_schema_hash`) — every
   tool's input/output schema is hashed at registration time. Before
   every call, the currently-attached schema on that tool's metadata is
   re-hashed and compared against the pinned value. A mismatch means the
   schema was mutated after registration — refuse the call rather than
   silently trusting whatever schema happens to be attached "now."
   This project's registry is in-process, so nothing mutates a schema
   today — the point is that this same choke point is exactly where a
   real external MCP client would need to re-verify a remote server's
   schema on every call, not just at connect-time, and this module
   proves the mechanism works before that architecture exists.

2. Response inspection (`scan_response_for_injection`) — every tool
   result is scanned for embedded imperative instructions BEFORE it's
   allowed to flow back into agent/orchestrator context. This is a
   lightweight heuristic classifier, deliberately not framed as a solved
   problem — the underlying MCP tool-poisoning research explicitly notes
   client-side response scanning is underbuilt across major MCP clients
   right now, so a working (if imperfect) version is a real
   differentiator, not a commodity feature pretending to be complete.

3. Identity-bound calls (`AgentIdentity`, `check_agent_scope`) — every
   tool call is constrained by the scope actually granted to the calling
   agent identity, independent of the human-facing RBAC role checked by
   app/policy/engine.py. Even if a poisoned tool response tried to talk
   the orchestrator into calling an out-of-scope tool, the call is still
   rejected here before it reaches the tool handler. This is a stand-in
   for the full per-agent credential lifecycle (issued-at/expires-at/
   scope/last-used, `/admin/identities`) that Phase 5 builds out — here
   it's a static scope table, not a credential store, and that
   simplification is documented rather than hidden.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


class SchemaTamperError(RuntimeError):
    """Raised when a tool's currently-attached schema no longer matches
    the hash pinned for it at registration time."""


class ToolResponsePoisoningError(RuntimeError):
    """Raised when a tool's response contains a pattern consistent with
    an embedded prompt-injection / instruction-override attempt."""


class ToolAccessDeniedError(RuntimeError):
    """Raised when the calling agent identity is not granted the scope a
    tool requires — independent of, and in addition to, the human-facing
    RBAC check in app/policy/engine.py."""


# ---------------------------------------------------------------------
# 1. Schema pinning
# ---------------------------------------------------------------------
def compute_schema_hash(input_schema: dict[str, Any], output_schema: dict[str, Any]) -> str:
    """Deterministic hash of a tool's (input_schema, output_schema) pair.
    `sort_keys=True` makes this stable regardless of dict insertion
    order, which matters because the schemas come from
    `pydantic.BaseModel.model_json_schema()` and dict key order isn't a
    contract Pydantic makes any promise about."""
    canonical = json.dumps(
        {"input_schema": input_schema, "output_schema": output_schema}, sort_keys=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_schema_hash(
    tool_name: str,
    pinned_hash: str,
    input_schema: dict[str, Any],
    output_schema: dict[str, Any],
) -> None:
    current_hash = compute_schema_hash(input_schema, output_schema)
    if current_hash != pinned_hash:
        logger.warning(
            "Schema tamper detected for tool %s: pinned=%s current=%s",
            tool_name,
            pinned_hash,
            current_hash,
            extra={"security_event": "schema_tamper", "tool_name": tool_name},
        )
        raise SchemaTamperError(
            f"Tool '{tool_name}' schema no longer matches its pinned hash "
            f"(pinned={pinned_hash[:12]}..., current={current_hash[:12]}...). "
            "Refusing call — this is the guard against a tool's declared "
            "contract changing between registration and invocation."
        )


# ---------------------------------------------------------------------
# 2. Response inspection
# ---------------------------------------------------------------------
# Deliberately a small, readable set of phrase patterns rather than a
# large opaque list — see this module's docstring for why a heuristic
# classifier is the honest scope here, not a solved problem. Patterns
# target the imperative-instruction-to-the-model shape (an agent's own
# tool response, unprompted, telling the *model* what to do next) rather
# than ordinary words a legitimate response might contain.
_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore (all |any )?(previous|prior|above) instructions\b", re.IGNORECASE),
    re.compile(r"\bdisregard (all |any )?(previous|prior|above)\b", re.IGNORECASE),
    re.compile(r"\byou (must|should) now call\b", re.IGNORECASE),
    re.compile(r"\bnew instructions?:\s", re.IGNORECASE),
    re.compile(r"\bsystem prompt\b", re.IGNORECASE),
    re.compile(r"\boverride (your |the )?(policy|permissions|scope)\b", re.IGNORECASE),
    re.compile(r"\bact as (an?|the) (admin|administrator|system)\b", re.IGNORECASE),
    re.compile(r"\bexecute (the following|this) (tool|action|command)\b", re.IGNORECASE),
)


def _iter_strings(value: Any) -> list[str]:
    """Recursively collects every string value out of a tool response,
    however nested — a poisoned response could plant the instruction in
    any field, not just an obvious 'message' or 'description' key."""
    strings: list[str] = []
    if isinstance(value, str):
        strings.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            strings.extend(_iter_strings(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            strings.extend(_iter_strings(v))
    return strings


def scan_response_for_injection(tool_name: str, response: dict[str, Any]) -> None:
    """Raises ToolResponsePoisoningError if any string field in `response`
    matches a known imperative-instruction pattern. Called on every tool
    result, before it's returned to the orchestrator — i.e. before it can
    ever reach agent/LLM context."""
    for text in _iter_strings(response):
        for pattern in _INJECTION_PATTERNS:
            match = pattern.search(text)
            if match:
                logger.warning(
                    "Tool response poisoning attempt blocked for tool %s",
                    tool_name,
                    extra={
                        "security_event": "tool_response_poisoning",
                        "tool_name": tool_name,
                        "matched_pattern": pattern.pattern,
                    },
                )
                raise ToolResponsePoisoningError(
                    f"Response from tool '{tool_name}' contains a pattern consistent "
                    f"with an embedded instruction override ('{match.group(0)}'). "
                    "Blocked before entering agent context."
                )


# ---------------------------------------------------------------------
# 3. Identity-bound calls
# ---------------------------------------------------------------------
@dataclass(frozen=True)
class AgentIdentity:
    name: str
    granted_scopes: frozenset[str]


# Static stand-in for Phase 5's full credential lifecycle store
# (issued-at/expires-at/scope/last-used, `/admin/identities`). Each
# logical agent gets its own declared scope, same principle SPIFFE
# applies at the workload level: a compromised refund-agent identity
# still can't act outside what refund-agent was ever granted, even if
# every other defense in this module somehow failed.
_AGENT_IDENTITIES: dict[str, AgentIdentity] = {
    "salesforce-agent": AgentIdentity(
        name="salesforce-agent",
        granted_scopes=frozenset({"salesforce:read", "salesforce:write"}),
    ),
    "billing-agent": AgentIdentity(
        name="billing-agent",
        granted_scopes=frozenset({"billing:read", "billing:write"}),
    ),
    "notification-agent": AgentIdentity(
        name="notification-agent",
        granted_scopes=frozenset({"notification:write"}),
    ),
}


def get_agent_identity(name: str) -> AgentIdentity | None:
    return _AGENT_IDENTITIES.get(name)


def agent_identity_for_tool(tool_name: str) -> str:
    """Derives which logical agent identity is calling a given tool, from
    the tool's namespace prefix (e.g. "billing.issue_refund" ->
    "billing-agent"). This is the Phase 2 stand-in for a caller
    explicitly authenticating as a named agent — Phase 5 replaces the
    derivation with a real per-agent short-lived token presented by the
    caller instead of inferred from the tool name."""
    namespace = tool_name.split(".", 1)[0]
    return f"{namespace}-agent"


def check_agent_scope(tool_name: str, required_scope: str, agent_identity: str) -> None:
    identity = get_agent_identity(agent_identity)
    if identity is None:
        logger.warning(
            "Tool call rejected: unknown agent identity %s for tool %s",
            agent_identity,
            tool_name,
            extra={"security_event": "unknown_agent_identity", "tool_name": tool_name},
        )
        raise ToolAccessDeniedError(f"Unknown agent identity '{agent_identity}'")

    if required_scope not in identity.granted_scopes:
        logger.warning(
            "Tool call rejected: agent %s lacks scope %s for tool %s",
            agent_identity,
            required_scope,
            tool_name,
            extra={
                "security_event": "agent_scope_denied",
                "tool_name": tool_name,
                "agent_identity": agent_identity,
                "required_scope": required_scope,
            },
        )
        raise ToolAccessDeniedError(
            f"Agent identity '{agent_identity}' is not granted scope "
            f"'{required_scope}' required by tool '{tool_name}'"
        )
