"""
SQLAlchemy ORM models backing the Phase 6 audit log.

Two tables, deliberately kept separate:

- `audit_events` — an APPEND-ONLY log. One row per state transition, ever.
  Never updated, never deleted. This is what a reviewer replays to
  reconstruct exactly what happened to one action, in order, with the
  reason for each step. `correlation_id` is what ties every row for one
  case together (it's simply the AgentAction's id — one action, one
  correlation id, since this project doesn't yet fan an action out into
  multiple downstream calls that would need a distinct correlation id
  from the action id. If it ever does, that's the seam to split them).

- `action_snapshots` — a mutable, upserted "current state" row per
  action. This is NOT the audit trail; it's what lets `GET
  /v1/agent/cases/{id}` and the approval endpoints read an action's
  current state correctly when the FastAPI process and the ARQ worker
  process are different processes (the real, production topology this
  project models — see ADR-0012). The in-memory ActionStore
  (app/agent/store.py) is a same-process fast-path cache in front of
  this table, not a replacement for it.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AuditEventRecord(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    action_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(32))
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32))
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    __table_args__ = (Index("ix_audit_events_correlation_created", "correlation_id", "created_at"),)


class ActionSnapshotRecord(Base):
    __tablename__ = "action_snapshots"

    action_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(255))
    state: Mapped[str] = mapped_column(String(32))
    payload_json: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
