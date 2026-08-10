from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from app.agent.state import AgentState
from app.policy.types import Role


class AuditEvent(BaseModel):
    action_id: str
    from_state: AgentState | None
    to_state: AgentState
    detail: str = ""
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AgentAction(BaseModel):
    """
    One proposed-and-tracked agent action from creation through to a
    terminal state. This is the object written to the audit log at every
    transition — Phase 6 persists these to Postgres; for now they live in
    memory (app/agent/store.py) and are written to structured logs.
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    case_id: str
    state: AgentState = AgentState.CREATED
    context: dict[str, Any] = Field(default_factory=dict)
    llm_context: dict[str, Any] = Field(default_factory=dict)
    proposed_tool: str | None = None
    proposed_args: dict[str, Any] = Field(default_factory=dict)
    caller_role: Role | None = None
    decision_reason: str = ""
    result: dict[str, Any] | None = None
    audit_trail: list[AuditEvent] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
