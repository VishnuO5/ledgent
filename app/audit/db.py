"""
Engine/session management for the audit log (ADR-0013).

Production target is Postgres (`docker/docker-compose.yml` already runs
one; set DATABASE_URL to point at it or a hosted Postgres like
Supabase/Neon). This sandbox and the test suite have no live Postgres
binary available, so the default falls back to a local SQLite file —
the exact same "documented, honest, pluggable backend" pattern already
used for Redis (fakeredis in tests, ADR-0004/0009) and for hosting
(Render's free tier, see README). SQLAlchemy's Core/ORM layer is
identical either way; only the connection URL changes. This is NOT a
"we'll swap it later and hope" placeholder — `configure_engine()` is the
one seam a real deployment touches, and nothing else in the codebase
knows or cares which database is behind it.

Phase 3/5/6 (ADR-0021, ADR-0022) share this exact engine/session/Base for
the Effect Ledger, Evidence Bundles, trace spans, and Agent Identity
tables rather than opening a second connection -- see the module
docstrings in app/ledger/models.py and app/identity/models.py for why.
The two imports below exist ONLY to register those tables on
`Base.metadata` before `configure_engine()` calls `create_all()` — they
are otherwise unused in this file, which is why they're marked noqa
rather than silently looking like dead imports.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.audit.models import Base
from app.config import settings
from app.identity import models as _identity_models  # noqa: F401  (registers agent_identities)
from app.ledger import (
    models as _ledger_models,  # noqa: F401  (registers ledger/evidence/trace tables)
)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def configure_engine(database_url: str | None = None) -> Engine:
    """(Re)configures the module-level engine. Called once at app/worker
    startup in production; called by the test fixture before every test
    with a fresh in-memory SQLite URL so tests never share audit state
    or touch a real file."""
    global _engine, _session_factory

    url = database_url or settings.database_url
    connect_args: dict = {}
    kwargs: dict = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        if ":memory:" in url:
            # A plain in-memory SQLite DB is per-connection; StaticPool
            # keeps every session on the same single connection so the
            # API and the (in-process, sandbox-mode) worker actually see
            # the same data, mirroring what a shared Postgres does.
            kwargs["poolclass"] = StaticPool

    _engine = create_engine(url, connect_args=connect_args, **kwargs)
    Base.metadata.create_all(_engine)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        configure_engine()
    return _engine  # type: ignore[return-value]


@contextmanager
def get_session() -> Iterator[Session]:
    if _session_factory is None:
        get_engine()
    # Not a runtime security/validation control (bandit B101) — get_engine()
    # unconditionally sets _session_factory or raises; this narrows the type
    # for mypy and would only ever fire on a real programming error.
    assert _session_factory is not None  # nosec B101
    session = _session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
