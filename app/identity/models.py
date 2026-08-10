"""
Phase 5 — Agent Identity & Credential Lifecycle (ADR-0022).

One row per logical agent identity (e.g. "refund-agent",
"entitlement-agent") -- NOT per human user; this project's RBAC layer
(app/policy/rbac.py) already models human/caller roles, and is
unaffected by this table. This models the separate, increasingly
board-level enterprise problem of non-human identities: service
accounts, agent credentials, and API keys that now outnumber human
identities in most enterprise environments and are frequently
over-scoped or long-lived because nothing enforces a lifecycle on them.

Deliberately ONE active row per agent_name (primary key), not an
append-only table: issuing a new credential for an agent overwrites its
row, which is what actually invalidates the previous token (see
app/identity/store.py -- verification checks the row's current
token_id, not just the token's own unexpired signature).

Shares `Base` with the audit log and the effect ledger for the same
reason ledger/models.py does -- see the comment there.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.audit.models import Base


class AgentIdentityRecord(Base):
    __tablename__ = "agent_identities"

    agent_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    token_id: Mapped[str] = mapped_column(String(64))
    scope_json: Mapped[str] = mapped_column(Text)  # JSON list[str]
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ttl_seconds: Mapped[int] = mapped_column()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
