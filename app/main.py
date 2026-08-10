from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

from app.agent.models import AgentAction
from app.agent.orchestrator import ApprovalError, resolve_approval, run_case
from app.agent.store import action_store
from app.audit.db import configure_engine
from app.audit.store import audit_store
from app.config import settings
from app.identity.store import identity_store
from app.integrations.salesforce import SalesforceClientError, get_account
from app.ledger.evidence import evidence_store
from app.ledger.store import ledger_store
from app.mcp import tools as _register_tools  # noqa: F401  (import registers all tools)
from app.mcp.registry import registry
from app.observability.logging_config import configure_logging
from app.observability.metrics import CASES_CREATED, QUEUE_JOBS_ENQUEUED, render_latest
from app.policy.types import Role
from app.queue.pool import get_arq_pool
from app.security.hmac_verify import verify_signature


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    configure_engine()
    yield


app = FastAPI(title="Ledgent", version="0.1.0", lifespan=_lifespan)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict:
    """Checks that required config is present. Deliberately doesn't call
    Salesforce here — a live auth check on every readiness probe would be
    slow and wasteful."""
    configured = bool(settings.sf_client_id and settings.sf_username)
    return {"status": "ready" if configured else "not_configured"}


@app.get("/metrics")
def metrics() -> Response:
    body, content_type = render_latest()
    return Response(content=body, media_type=content_type)


@app.get("/v1/salesforce/accounts/{account_id}")
def read_account(account_id: str) -> dict:
    try:
        return get_account(account_id)
    except SalesforceClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/v1/mcp/tools")
def list_mcp_tools() -> list[dict]:
    """Lists every registered MCP tool and its risk/scope metadata — useful
    for confirming what the agent can call, and what the policy gate sees
    when it evaluates a proposed action."""
    return [tool.model_dump() for tool in registry.list_tools()]


class RunCaseRequest(BaseModel):
    case_id: str
    subscription_id: str
    caller_role: Role = Role.AGENT


class RunCaseSyncRequest(RunCaseRequest):
    pass


@app.post("/v1/agent/cases", status_code=202)
async def create_agent_case(payload: RunCaseRequest) -> dict:
    """
    Phase 6: this is now async. The request enqueues a job onto the ARQ
    task queue and returns 202 Accepted immediately with the action id to
    poll — it does NOT block the request thread waiting for context
    gathering, reasoning, policy evaluation, and (if approved) an actual
    HTTP call to the billing service to all finish. A CREATED placeholder
    is saved synchronously first, so GET /v1/agent/cases/{id} returns
    something valid the instant this call returns, even before the
    worker has picked the job up.

    See POST /v1/agent/cases/sync for the old blocking behavior, kept for
    callers (and the Phase 0-5 test suite) that want a result in one
    round trip.
    """
    action_id = str(uuid4())
    placeholder = AgentAction(
        id=action_id, case_id=payload.case_id, caller_role=payload.caller_role
    )
    action_store.save(placeholder)

    pool = await get_arq_pool()
    await pool.enqueue_job(
        "run_case_task",
        action_id=action_id,
        case_id=payload.case_id,
        subscription_id=payload.subscription_id,
        caller_role_value=payload.caller_role.value,
    )
    QUEUE_JOBS_ENQUEUED.inc()
    CASES_CREATED.labels(dispatch_mode="async_queued").inc()
    return {"action_id": action_id, "case_id": payload.case_id, "status": "queued"}


@app.post("/v1/agent/cases/sync")
def create_agent_case_sync(payload: RunCaseSyncRequest) -> dict:
    """Runs one case through the agent end to end, in-request, and returns
    the full action including its complete audit trail. Useful for local
    testing/demos without standing up a worker process; the async
    endpoint above is the one a real client should use."""
    CASES_CREATED.labels(dispatch_mode="sync").inc()
    action = run_case(
        case_id=payload.case_id,
        subscription_id=payload.subscription_id,
        caller_role=payload.caller_role,
    )
    return action.model_dump()


@app.get("/v1/agent/cases/{action_id}")
def get_agent_case(action_id: str) -> dict:
    action = action_store.get(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    return action.model_dump()


@app.get("/v1/audit/{action_id}")
def get_audit_timeline(action_id: str) -> dict:
    """Reconstructs the full, ordered event history for one action from
    the append-only audit log — every proposal, policy decision,
    approval/rejection, and execution outcome, each with its own
    timestamp and reason. This is the "walk me through what happened"
    endpoint a real reviewer or an interviewer would reach for."""
    timeline = audit_store.get_timeline(action_id)
    if not timeline:
        raise HTTPException(status_code=404, detail="No audit events for that action id")
    return {"correlation_id": action_id, "events": timeline}


class ApprovalRequest(BaseModel):
    resolver_role: Role


@app.post("/v1/approvals/{action_id}/approve")
async def approve_action(action_id: str, request: Request, x_signature: str = Header(...)) -> dict:
    """
    Requires a valid HMAC-SHA256 signature over the raw request body,
    verified BEFORE the body is parsed or trusted for anything — this
    models a real approval-webhook callback (e.g. a Slack approval button
    or an email link), not just an internal role check.
    """
    body = await request.body()
    if not verify_signature(body, x_signature):
        raise HTTPException(status_code=401, detail="Invalid HMAC signature")

    payload = ApprovalRequest.model_validate_json(body)
    try:
        action = resolve_approval(action_id, approve=True, resolver_role=payload.resolver_role)
        return action.model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/v1/approvals/{action_id}/reject")
async def reject_action(action_id: str, request: Request, x_signature: str = Header(...)) -> dict:
    body = await request.body()
    if not verify_signature(body, x_signature):
        raise HTTPException(status_code=401, detail="Invalid HMAC signature")

    payload = ApprovalRequest.model_validate_json(body)
    try:
        action = resolve_approval(action_id, approve=False, resolver_role=payload.resolver_role)
        return action.model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


# ---------------------------------------------------------------------
# Phase 9 — dashboard aggregate read endpoints (ADR-0021/0022 data layer)
#
# These serve the data a future 5-page dashboard (Command Center, Action
# & Evidence Explorer, Reconciliation Board, Agent Fleet & Identity,
# Policy & Approvals) reads from. Deliberately READ-ONLY and additive:
# nothing above this point changes, and none of these endpoints perform
# RBAC-gated agent actions -- they expose the same audit/ledger/identity
# data the rest of this file already writes, through app.audit.store,
# app.ledger.store, app.ledger.evidence, and app.identity.store, each of
# which remains the single owner of its own table. Building the actual
# frontend that calls these is separate, later work (see ADR-0021's
# "What This Does Not Do" and the accompanying build notes) -- shipping
# an untested, hastily-built UI on top of a real backend would be a
# worse outcome than shipping the tested data layer on its own first.
# ---------------------------------------------------------------------


@app.get("/api/dashboard/summary")
def dashboard_summary() -> dict:
    """The Command Center's headline numbers. Every figure here is a
    direct count over real ledger/identity rows -- no invented
    "confidence score" or estimated metric."""
    ledger_rows = ledger_store.list_all(limit=5000)
    settled_or_reconciled = [r for r in ledger_rows if r["status"] in ("SETTLED", "RECONCILED")]
    diverged = [r for r in ledger_rows if r["status"] in ("UNKNOWN", "RECONCILING")]
    reconciled = [r for r in ledger_rows if r["status"] == "RECONCILED"]
    escalated = [r for r in ledger_rows if r["status"] == "ESCALATED"]
    identities = identity_store.list_identities()

    reconciliation_attempts = len(reconciled) + len(escalated)
    reconciliation_success_rate = (
        len(reconciled) / reconciliation_attempts if reconciliation_attempts else None
    )

    return {
        "verified_outcomes": len(settled_or_reconciled),
        "actions_processed": len(ledger_rows),
        "divergence_rate": (len(diverged) / len(ledger_rows)) if ledger_rows else 0.0,
        "reconciliation_success_rate": reconciliation_success_rate,
        "pending_reconciliations": len(ledger_store.list_unresolved()),
        "active_agent_identities": sum(1 for i in identities if not i["revoked"]),
        "stale_agent_identities": sum(1 for i in identities if i["stale"]),
    }


@app.get("/api/actions")
def list_actions(limit: int = 50, offset: int = 0, state: str | None = None) -> dict:
    """Paginated, optionally state-filtered feed for the Action &
    Evidence Explorer view. `state`, if given, must be one of
    AgentState's values (e.g. "SUCCEEDED", "RECONCILIATION_NEEDED")."""
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 200")
    rows = audit_store.list_action_snapshots(limit=limit, offset=offset, state=state)
    return {"actions": rows, "limit": limit, "offset": offset}


@app.get("/api/actions/{action_id}/evidence")
def get_action_evidence(action_id: str) -> dict:
    """The full Evidence Bundle for one action: what tool was called,
    what policy decision allowed it, before/after state, and hashes of
    the request/response -- the answer to a Security/Privacy reviewer's
    "show me exactly what happened here" question (ADR-0021)."""
    bundles = evidence_store.get_for_action(action_id)
    if not bundles:
        raise HTTPException(status_code=404, detail="No evidence bundle for that action id")
    return {"action_id": action_id, "evidence": bundles}


@app.get("/api/reconciliation/board")
def reconciliation_board() -> dict:
    """Every effect-ledger row grouped by status -- the Kanban-style
    Reconciliation Board: PENDING / SETTLED / UNKNOWN / RECONCILING /
    RECONCILED / ESCALATED / FAILED columns, most recent first within
    each column."""
    rows = ledger_store.list_all(limit=1000)
    board: dict[str, list[dict]] = {}
    for row in rows:
        board.setdefault(row["status"], []).append(row)
    return {"columns": board}


@app.get("/api/agents")
def list_agent_identities() -> dict:
    """The Agent Fleet & Identity roster: every live credential, its
    scope, its age, and whether it's stale or has been revoked (ADR-0022).
    This is the NHI inventory view."""
    return {"agents": identity_store.list_identities()}
