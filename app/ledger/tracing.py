"""
Lightweight per-stage tracing (Phase 6 / ADR-0021).

This is deliberately NOT OpenTelemetry/Tempo. It's a single
correlation_id (the AgentAction id, matching the audit log's existing
convention -- see app/audit/models.py) flowing through one table with a
stage name and a duration in milliseconds. That is enough to answer
"where did the time go for this action" without deploying a collector,
an exporter, and a backend this project has no real traffic to justify.
Say so plainly rather than dressing this up as full distributed tracing
it isn't -- that's a stronger, more honest answer to a follow-up
question than pretending otherwise.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select

from app.audit.db import get_session
from app.ledger.models import TraceSpanRecord


class TraceStore:
    def record_span(self, *, correlation_id: str, stage: str, duration_ms: float) -> None:
        with get_session() as session:
            session.add(
                TraceSpanRecord(correlation_id=correlation_id, stage=stage, duration_ms=duration_ms)
            )

    def get_waterfall(self, correlation_id: str) -> list[dict]:
        with get_session() as session:
            rows = (
                session.execute(
                    select(TraceSpanRecord)
                    .where(TraceSpanRecord.correlation_id == correlation_id)
                    .order_by(TraceSpanRecord.id.asc())
                )
                .scalars()
                .all()
            )
            return [
                {
                    "stage": row.stage,
                    "duration_ms": row.duration_ms,
                    "started_at": row.started_at.isoformat(),
                }
                for row in rows
            ]


trace_store = TraceStore()


@contextmanager
def span(correlation_id: str, stage: str) -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        duration_ms = (time.perf_counter() - start) * 1000
        trace_store.record_span(correlation_id=correlation_id, stage=stage, duration_ms=duration_ms)
