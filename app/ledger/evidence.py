"""
EvidenceStore — one bundle per executed write, answering "what would you
show a Security/Privacy reviewer for this specific action" (ADR-0021).
Deliberately narrow: this project's actual policy engine, actual tool
registry, and actual before/after state -- not an invented "confidence
score" or any other metric this project can't back up under a follow-up
question.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from app.audit.db import get_session
from app.ledger.effect_keys import hash_payload
from app.ledger.models import EvidenceBundleRecord


class EvidenceStore:
    def record(
        self,
        *,
        action_id: str,
        tool_name: str,
        policy_decision: str,
        before_state: dict[str, Any] | None,
        after_state: dict[str, Any] | None,
        request_payload: dict[str, Any],
        response_payload: dict[str, Any] | None,
    ) -> None:
        record = EvidenceBundleRecord(
            action_id=action_id,
            tool_name=tool_name,
            policy_decision=policy_decision,
            before_state_json=json.dumps(before_state, default=str),
            after_state_json=json.dumps(after_state, default=str),
            request_hash=hash_payload(request_payload),
            response_hash=hash_payload(response_payload) if response_payload is not None else None,
        )
        with get_session() as session:
            session.add(record)

    def get_for_action(self, action_id: str) -> list[dict[str, Any]]:
        with get_session() as session:
            rows = (
                session.execute(
                    select(EvidenceBundleRecord)
                    .where(EvidenceBundleRecord.action_id == action_id)
                    .order_by(EvidenceBundleRecord.id.asc())
                )
                .scalars()
                .all()
            )
            return [
                {
                    "id": row.id,
                    "action_id": row.action_id,
                    "tool_name": row.tool_name,
                    "policy_decision": row.policy_decision,
                    "before_state": json.loads(row.before_state_json),
                    "after_state": json.loads(row.after_state_json),
                    "request_hash": row.request_hash,
                    "response_hash": row.response_hash,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]


evidence_store = EvidenceStore()
