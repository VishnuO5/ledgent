"""
Phase 6 — Effect Ledger, Evidence Bundle, and trace-span ORM models.

Deliberately reuse `Base` from app.audit.models instead of declaring a
second `DeclarativeBase` — this project already made the "one Postgres
instance, one metadata object" decision for the audit log (ADR-0013);
splitting the ledger onto a second Base would mean either a second
engine (contradicting ADR-0013's rationale) or manually unioning two
`Base.metadata` objects at create_all() time. Sharing the audit Base
means app.audit.db.configure_engine()'s existing
`Base.metadata.create_all(_engine)` call creates these tables too, for
free, as long as this module has been imported at least once first.
app/audit/db.py imports it for exactly that reason — see the comment
there.

Three tables:

- `effect_ledger` — one row per (action_id, effect_key) attempt. This is
  the generalized transactional-outbox pattern applied to a non-database
  side effect (a billing refund call): every write this agent makes gets
  tracked PENDING -> SETTLED, or PENDING -> UNKNOWN when the outcome is
  ambiguous (e.g. the HTTP call timed out after the billing service may
  or may not have already committed it), never straight to a silent
  FAILED that could mask an actually-applied effect. `effect_key` is
  semantic (e.g. "refund:sub_1001:4999"), not just an attempt UUID --
  that's what lets two different agent actions for the same real-world
  effect be recognized as the same effect rather than two independent
  ones (see app/ledger/effect_keys.py and ADR-0021).

- `evidence_bundles` — one row per executed write, capturing what the
  agent saw, what it called, what policy allowed it, and hashes of the
  request/response. This is the project's answer to "what would you show
  a security/privacy reviewer for one specific action" (ADR-0021).

- `trace_spans` — a lightweight, single-correlation-id-per-action
  per-stage timing table. This is an explicitly scoped stand-in for a
  real OpenTelemetry/Tempo deployment (see ADR-0014's existing scope
  note on metrics) -- not a claim that this project ships distributed
  tracing.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.audit.models import Base


class EffectLedgerRecord(Base):
    __tablename__ = "effect_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action_id: Mapped[str] = mapped_column(String(64), index=True)
    # No `index=True` here: the composite index below already leads with
    # effect_key, so a second single-column index would duplicate it
    # under SQLAlchemy's default index-naming convention.
    effect_key: Mapped[str] = mapped_column(String(255))
    tool_name: Mapped[str] = mapped_column(String(128))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    # PENDING | SETTLED | UNKNOWN | RECONCILING | RECONCILED | COMPENSATED
    # | ESCALATED | FAILED -- see app.ledger.store.EffectStatus.
    status: Mapped[str] = mapped_column(String(24), index=True)
    request_json: Mapped[str] = mapped_column(Text, default="{}")
    response_json: Mapped[str] = mapped_column(Text, default="{}")
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str] = mapped_column(Text, default="")
    resolution_detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (Index("ix_effect_ledger_effect_key_created", "effect_key", "created_at"),)


class EvidenceBundleRecord(Base):
    __tablename__ = "evidence_bundles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # No `index=True` here: __table_args__ below declares the same index
    # explicitly by name -- declaring both duplicates it under
    # SQLAlchemy's default naming convention and fails at create_all().
    action_id: Mapped[str] = mapped_column(String(64))
    tool_name: Mapped[str] = mapped_column(String(128))
    policy_decision: Mapped[str] = mapped_column(Text, default="")
    before_state_json: Mapped[str] = mapped_column(Text, default="null")
    after_state_json: Mapped[str] = mapped_column(Text, default="null")
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    __table_args__ = (Index("ix_evidence_bundles_action_id", "action_id"),)


class TraceSpanRecord(Base):
    __tablename__ = "trace_spans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # No `index=True` here: __table_args__ below declares the same index
    # explicitly by name -- see the identical note on EvidenceBundleRecord.
    correlation_id: Mapped[str] = mapped_column(String(64))
    stage: Mapped[str] = mapped_column(String(64))
    duration_ms: Mapped[float] = mapped_column(Float)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    __table_args__ = (Index("ix_trace_spans_correlation_id", "correlation_id"),)
