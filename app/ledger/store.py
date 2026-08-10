"""
LedgerStore is the one place that writes to or reads from the
`effect_ledger` table, the same "one module owns one table" discipline
app/audit/store.py and app/security/idempotency.py already follow.

Status lifecycle (ADR-0021):

    PENDING -> SETTLED                  (tool call returned successfully)
    PENDING -> UNKNOWN                  (ambiguous outcome, e.g. a timeout
                                          -- see BillingTimeoutError)
    PENDING -> FAILED                   (a definite, non-ambiguous failure
                                          -- nothing was sent, or the
                                          downstream system rejected it
                                          cleanly with a 4xx)
    UNKNOWN -> RECONCILING              (app.agent.reconciler picked it up)
    RECONCILING -> RECONCILED           (compensator confirmed the true
                                          outcome, one way or the other)
    RECONCILING -> UNKNOWN              (still ambiguous; another sweep
                                          will retry, up to a cap)
    RECONCILING -> ESCALATED            (cap exceeded; needs a human)

FAILED and RECONCILED/ESCALATED are the only true terminal ledger
states. SETTLED is also terminal in practice (nothing currently reopens
a settled effect), but is kept distinct from RECONCILED so a reviewer
can immediately tell "this succeeded cleanly the first time" from "this
succeeded, but only after a reconciliation sweep resolved an ambiguous
timeout" -- which is precisely the distinction an interviewer's "what
happens when billing times out mid-write" question is asking about.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from sqlalchemy import select

from app.audit.db import get_session
from app.ledger.effect_keys import hash_payload
from app.ledger.models import EffectLedgerRecord

logger = logging.getLogger(__name__)


class EffectStatus(str, Enum):
    PENDING = "PENDING"
    SETTLED = "SETTLED"
    UNKNOWN = "UNKNOWN"
    RECONCILING = "RECONCILING"
    RECONCILED = "RECONCILED"
    ESCALATED = "ESCALATED"
    FAILED = "FAILED"


class LedgerStore:
    def record_intent(
        self,
        *,
        action_id: str,
        effect_key: str,
        tool_name: str,
        request_payload: dict[str, Any],
    ) -> int:
        """Called right before the tool call is made. Returns the new
        ledger row's id so callers don't need a second lookup."""
        prior_attempts = self._count_attempts_since_last_resolution(effect_key)
        record = EffectLedgerRecord(
            action_id=action_id,
            effect_key=effect_key,
            tool_name=tool_name,
            attempt=prior_attempts + 1,
            status=EffectStatus.PENDING.value,
            request_json=json.dumps(request_payload, default=str),
            request_hash=hash_payload(request_payload),
        )
        with get_session() as session:
            session.add(record)
            session.flush()
            return record.id

    def mark_settled(self, *, action_id: str, effect_key: str, response_payload: dict) -> None:
        self._update_latest(
            action_id=action_id,
            effect_key=effect_key,
            status=EffectStatus.SETTLED,
            response_payload=response_payload,
        )

    def mark_failed(self, *, action_id: str, effect_key: str, error: str) -> None:
        self._update_latest(
            action_id=action_id,
            effect_key=effect_key,
            status=EffectStatus.FAILED,
            error_detail=error,
        )

    def mark_unknown(self, *, action_id: str, effect_key: str, error: str) -> None:
        self._update_latest(
            action_id=action_id,
            effect_key=effect_key,
            status=EffectStatus.UNKNOWN,
            error_detail=error,
        )

    def mark_reconciling(self, *, action_id: str, effect_key: str) -> None:
        self._update_latest(
            action_id=action_id, effect_key=effect_key, status=EffectStatus.RECONCILING
        )

    def mark_reconciled(
        self,
        *,
        action_id: str,
        effect_key: str,
        resolution_detail: str,
        response_payload: dict | None = None,
    ) -> None:
        self._update_latest(
            action_id=action_id,
            effect_key=effect_key,
            status=EffectStatus.RECONCILED,
            resolution_detail=resolution_detail,
            response_payload=response_payload,
        )

    def mark_escalated(self, *, action_id: str, effect_key: str, resolution_detail: str) -> None:
        self._update_latest(
            action_id=action_id,
            effect_key=effect_key,
            status=EffectStatus.ESCALATED,
            resolution_detail=resolution_detail,
        )

    def get_latest(self, effect_key: str) -> dict[str, Any] | None:
        with get_session() as session:
            row = (
                session.execute(
                    select(EffectLedgerRecord)
                    .where(EffectLedgerRecord.effect_key == effect_key)
                    .order_by(EffectLedgerRecord.id.desc())
                    .limit(1)
                )
                .scalars()
                .first()
            )
            return self._to_dict(row) if row else None

    def list_all(self, limit: int = 500) -> list[dict[str, Any]]:
        """Every ledger row, most recent first — this is what the
        Reconciliation Board (Phase 9) groups into PENDING/SETTLED/
        UNKNOWN/RECONCILING/RECONCILED/ESCALATED/FAILED columns.
        Deliberately not deduplicated to "latest per effect_key" here —
        the board is meant to show the real attempt history, and the
        caller can group/dedupe however the view actually needs."""
        with get_session() as session:
            rows = (
                session.execute(
                    select(EffectLedgerRecord).order_by(EffectLedgerRecord.id.desc()).limit(limit)
                )
                .scalars()
                .all()
            )
            return [self._to_dict(r) for r in rows]

    def list_unresolved(self) -> list[dict[str, Any]]:
        """Every effect currently in UNKNOWN — this is what a reconciliation
        sweep (a cron job, or a manual `reconcile_all()` call) iterates
        over. RECONCILING rows are deliberately excluded: a row already
        being worked should not be picked up by a second concurrent
        sweep."""
        with get_session() as session:
            rows = (
                session.execute(
                    select(EffectLedgerRecord).where(
                        EffectLedgerRecord.status == EffectStatus.UNKNOWN.value
                    )
                )
                .scalars()
                .all()
            )
            return [self._to_dict(r) for r in rows]

    #: Statuses that close out an effect's current incident. A row in one
    #: of these is where attempt-counting must stop when walking
    #: backward from the newest row — see `_count_attempts_since_last_resolution`.
    _TERMINAL_STATUSES = frozenset(
        {
            EffectStatus.SETTLED.value,
            EffectStatus.RECONCILED.value,
            EffectStatus.ESCALATED.value,
            EffectStatus.FAILED.value,
        }
    )

    def _count_attempts_since_last_resolution(self, effect_key: str) -> int:
        """
        How many attempts the CURRENT, still-open incident for this
        effect_key has had — NOT the all-time count of every row that
        has ever existed for this key.

        This distinction matters for a real, if infrequent, case a naive
        `len(all rows for this effect_key)` gets wrong: the same
        subscription being refunded the identical amount on two
        genuinely separate, unrelated occasions (e.g. re-subscribing and
        cancelling again later) produces the same semantic effect_key
        both times. Counting all-time history would let a long-since-
        SETTLED first refund inflate the attempt counter of the second,
        completely unrelated refund, and could push it straight to
        `reconcile()`'s escalation cap before it ever had a real retry.

        Walking backward from the newest row and stopping at (not
        counting) the first TERMINAL row gives exactly "attempts since
        this incident started": zero if the most recent row is already
        terminal (the next record_intent() is a fresh incident, attempt
        1), or the count of open (PENDING/UNKNOWN/RECONCILING) rows
        since the last terminal one otherwise.

        Caught by tests/test_seed_script.py's determinism test at scale
        (three actions out of 120 diverged between two identical runs)
        — not a hypothetical edge case.
        """
        with get_session() as session:
            rows = (
                session.execute(
                    select(EffectLedgerRecord)
                    .where(EffectLedgerRecord.effect_key == effect_key)
                    .order_by(EffectLedgerRecord.id.desc())
                )
                .scalars()
                .all()
            )
            count = 0
            for row in rows:
                if row.status in self._TERMINAL_STATUSES:
                    break
                count += 1
            return count

    def _update_latest(
        self,
        *,
        action_id: str,
        effect_key: str,
        status: EffectStatus,
        response_payload: dict | None = None,
        error_detail: str | None = None,
        resolution_detail: str | None = None,
    ) -> None:
        with get_session() as session:
            row = (
                session.execute(
                    select(EffectLedgerRecord)
                    .where(
                        EffectLedgerRecord.action_id == action_id,
                        EffectLedgerRecord.effect_key == effect_key,
                    )
                    .order_by(EffectLedgerRecord.id.desc())
                    .limit(1)
                )
                .scalars()
                .first()
            )
            if row is None:
                logger.warning(
                    "No ledger row found to update for action_id=%s effect_key=%s",
                    action_id,
                    effect_key,
                )
                return
            row.status = status.value
            row.updated_at = datetime.now(UTC)
            if response_payload is not None:
                row.response_json = json.dumps(response_payload, default=str)
                row.response_hash = hash_payload(response_payload)
            if error_detail is not None:
                row.error_detail = error_detail
            if resolution_detail is not None:
                row.resolution_detail = resolution_detail

    @staticmethod
    def _to_dict(row: EffectLedgerRecord) -> dict[str, Any]:
        return {
            "id": row.id,
            "action_id": row.action_id,
            "effect_key": row.effect_key,
            "tool_name": row.tool_name,
            "attempt": row.attempt,
            "status": row.status,
            "request": json.loads(row.request_json),
            "response": json.loads(row.response_json) if row.response_json != "{}" else None,
            "request_hash": row.request_hash,
            "response_hash": row.response_hash,
            "error_detail": row.error_detail,
            "resolution_detail": row.resolution_detail,
            "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat(),
        }


ledger_store = LedgerStore()
