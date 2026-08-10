"""
In-process registry of MCP tools available to the agent. Kept in-process
for this project's scale (ADR-0002 / ADR-0006); if an external MCP client
ever needs to reach these tools over stdio or SSE, app/mcp/server.py wraps
this same registry with the official MCP SDK rather than duplicating tool
logic.

Phase 2 (ADR-0022) adds the MCP trust boundary on top of the existing
contract validation: every tool's schema is hash-pinned at registration
and re-verified before every call, every tool response is scanned for
embedded instruction-injection patterns before it's returned to the
caller, and every call is bound to the calling agent identity's granted
scope. See app/mcp/security.py for the mechanisms; this file is just the
choke point that wires them in, same as it already was the one choke
point for input/output schema validation.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jsonschema

from app.mcp.security import (
    check_agent_scope,
    compute_schema_hash,
    scan_response_for_injection,
    verify_schema_hash,
)
from app.mcp.types import ToolMetadata

logger = logging.getLogger(__name__)


class ToolContractError(ValueError):
    """Raised when a call into a registered tool doesn't match its
    declared input_schema, or the tool's own return value doesn't match
    its declared output_schema. See ADR-0017 and
    tests/test_mcp_contracts.py — this is what makes `input_schema` /
    `output_schema` on ToolMetadata load-bearing instead of decorative,
    matching the standard this file's own docstring already set for the
    rest of the metadata."""


@dataclass
class RegisteredTool:
    metadata: ToolMetadata
    handler: Callable[..., dict[str, Any]]
    # Phase 2 (ADR-0022): the schema hash pinned at registration time —
    # see app/mcp/security.py for why this is re-verified on every call
    # rather than trusted once.
    schema_hash: str


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(self, metadata: ToolMetadata, handler: Callable[..., dict[str, Any]]) -> None:
        if metadata.name in self._tools:
            raise ValueError(f"Tool already registered: {metadata.name}")
        schema_hash = compute_schema_hash(metadata.input_schema, metadata.output_schema)
        self._tools[metadata.name] = RegisteredTool(
            metadata=metadata, handler=handler, schema_hash=schema_hash
        )
        logger.info(
            "Registered MCP tool: %s (risk=%s, schema_hash=%s)",
            metadata.name,
            metadata.risk_level,
            schema_hash[:12],
        )

    def get(self, name: str) -> RegisteredTool:
        if name not in self._tools:
            raise KeyError(f"Unknown tool: {name}")
        return self._tools[name]

    def list_tools(self) -> list[ToolMetadata]:
        return [t.metadata for t in self._tools.values()]

    def call(self, name: str, agent_identity: str | None = None, **kwargs: Any) -> dict[str, Any]:
        """Validates `kwargs` against the tool's `input_schema` BEFORE the
        handler runs at all — a malformed call never reaches Salesforce
        or the billing service, it fails fast with a clear, structured
        error instead of whatever exception the underlying client
        happens to raise for bad input. The handler's return value is
        then validated against `output_schema` before being handed back,
        so a caller (the orchestrator, a future dashboard) can trust the
        shape of what it gets without re-checking it — the same
        "explainable and reversible" trust the project's Design Goals
        section asks for, extended down to the tool-call boundary
        itself.

        Phase 2 (ADR-0022) adds three checks around that existing
        contract validation, all fail-closed:

        1. Schema re-verification — the tool's currently-attached schema
           is re-hashed and compared against the hash pinned at
           registration, before input validation runs at all.
        2. Identity-bound scope check — if `agent_identity` is provided,
           the call is rejected unless that identity is granted the
           tool's `required_scope`. This is independent of, and
           additional to, the human-facing RBAC check the policy engine
           already runs in app/policy/engine.py before this method is
           ever called.
        3. Response inspection — the tool's raw result is scanned for
           embedded instruction-injection patterns before it's validated
           against the output contract and returned to the caller.
        """
        tool = self.get(name)

        verify_schema_hash(
            name, tool.schema_hash, tool.metadata.input_schema, tool.metadata.output_schema
        )

        if agent_identity is not None:
            check_agent_scope(name, tool.metadata.required_scope, agent_identity)

        try:
            jsonschema.validate(instance=kwargs, schema=tool.metadata.input_schema)
        except jsonschema.ValidationError as exc:
            raise ToolContractError(
                f"Call to '{name}' violates its input_schema: {exc.message}"
            ) from exc

        logger.info("Calling MCP tool: %s args=%s agent_identity=%s", name, kwargs, agent_identity)
        result = tool.handler(**kwargs)

        scan_response_for_injection(name, result)

        try:
            jsonschema.validate(instance=result, schema=tool.metadata.output_schema)
        except jsonschema.ValidationError as exc:
            raise ToolContractError(
                f"Result from '{name}' violates its output_schema: {exc.message}"
            ) from exc

        return result


registry = ToolRegistry()
