"""
AuditStore is the one place in the codebase that writes to or reads from
the audit_events / action_snapshots tables. The orchestrator never talks
to SQLAlchemy directly (app/agent/orchestrator.py and app/agent/store.py
both go through this module) — that keeps the persistence concern in one
place, the same way app/security/idempotency.py is the only thing that
touches Redis for idempotency.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.audit.db import get_session
from app.audit.models import ActionSnapshotRecord, AuditEventRecord

if TYPE_CHECKING:
    from app.agent.models import AgentAction
    from app.agent.state import AgentState

logger = logging.getLogger(__name__)

# Which (from_state -> to_state) transitions represent a POLICY_DECISION
# or an EXECUTION_RESULT rather than a plain STATE_TRANSITION. Kept as a
# tiny lookup instead of scattering "if to_state == X" checks around —
# this is the only place that classifies a transition's event_type.
_POLICY_DECISION_TARGETS = {"REJECTED", "APPROVAL_REQUIRED", "APPROVED"}
_EXECUTION_RESULT_SOURCES = {"EXECUTING"}
_APPROVAL_SOURCES = {"APPROVAL_REQUIRED"}


def _classify_event_type(from_state: str | None, to_state: str) -> str:
    if from_state == "POLICY_CHECK" and to_state in _POLICY_DECISION_TARGETS:
        return "POLICY_DECISION"
    if from_state in _EXECUTION_RESULT_SOURCES:
        return "EXECUTION_RESULT"
    if from_state in _APPROVAL_SOURCES:
        return "APPROVAL_DECISION"
    return "STATE_TRANSITION"


class AuditStore:
    def record_event(
        self,
        *,
        action_id: str,
        case_id: str,
        from_state: AgentState | None,
        to_state: AgentState,
        detail: str,
        actor_role: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        from_value = from_state.value if from_state is not None else None
        to_value = to_state.value
        record = AuditEventRecord(
            correlation_id=action_id,
            action_id=action_id,
            case_id=case_id,
            event_type=_classify_event_type(from_value, to_value),
            from_state=from_value,
            to_state=to_value,
            actor_role=actor_role,
            detail=detail,
            payload_json=json.dumps(payload or {}, default=str),
        )
        with get_session() as session:
            session.add(record)

    def get_timeline(self, correlation_id: str) -> list[dict[str, Any]]:
        """Reconstructs the full ordered history of one action — every
        proposal, policy decision, approval, execution, and outcome —
        keyed by correlation_id. This is what an interviewer's "walk me
        through what happened to this refund" question is answered with."""
        with get_session() as session:
            rows = (
                session.execute(
                    select(AuditEventRecord)
                    .where(AuditEventRecord.correlation_id == correlation_id)
                    .order_by(AuditEventRecord.id.asc())
                )
                .scalars()
                .all()
            )
            return [
                {
                    "id": row.id,
                    "correlation_id": row.correlation_id,
                    "action_id": row.action_id,
                    "case_id": row.case_id,
                    "event_type": row.event_type,
                    "from_state": row.from_state,
                    "to_state": row.to_state,
                    "actor_role": row.actor_role,
                    "detail": row.detail,
                    "payload": json.loads(row.payload_json),
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]

    def persist_action_snapshot(self, action: AgentAction) -> None:
        """Upserts the current full state of an action. This is the
        cross-process source of truth an ARQ worker (which runs `run_case`
        to completion off the request thread) and the FastAPI process
        (which serves GET /v1/agent/cases/{id} and the approval endpoints)
        both read from — see ADR-0012."""
        payload_json = action.model_dump_json()
        with get_session() as session:
            existing = session.get(ActionSnapshotRecord, action.id)
            if existing is None:
                session.add(
                    ActionSnapshotRecord(
                        action_id=action.id,
                        case_id=action.case_id,
                        state=action.state.value,
                        payload_json=payload_json,
                    )
                )
            else:
                existing.state = action.state.value
                existing.payload_json = payload_json

    def list_action_snapshots(
        self, *, limit: int = 50, offset: int = 0, state: str | None = None
    ) -> list[dict[str, Any]]:
        """Phase 9: the paginated, optionally state-filtered feed the
        Action & Evidence Explorer view reads from -- most recently
        updated first. Returns plain dicts (not AgentAction objects) so
        the API layer can serve them directly without re-validating
        every row through Pydantic on every page load."""
        with get_session() as session:
            query = select(ActionSnapshotRecord).order_by(ActionSnapshotRecord.updated_at.desc())
            if state is not None:
                query = query.where(ActionSnapshotRecord.state == state)
            rows = session.execute(query.offset(offset).limit(limit)).scalars().all()
            return [
                {
                    "action_id": row.action_id,
                    "case_id": row.case_id,
                    "state": row.state,
                    "updated_at": row.updated_at.isoformat(),
                }
                for row in rows
            ]

    def load_action_snapshot(self, action_id: str) -> AgentAction | None:
        from app.agent.models import AgentAction  # local import: avoids a cycle

        with get_session() as session:
            row = session.get(ActionSnapshotRecord, action_id)
            if row is None:
                return None
            return AgentAction.model_validate_json(row.payload_json)


audit_store = AuditStore()
