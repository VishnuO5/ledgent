"""
Prometheus metrics, exposed at GET /metrics in Prometheus text format.

Scope is deliberately narrow (ADR-0015): counters and one histogram that
answer real operational questions this project's README claims to
answer -- "how many actions got auto-approved vs. sent to a human", "how
often does the idempotency guard actually fire", "how long does a case
take end to end". This is NOT a full OpenTelemetry/Tempo tracing stack;
that is explicitly out of scope per the project plan (Section 8). A
Counter and a Histogram from prometheus_client cover everything below.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

# --- Case / agent lifecycle -------------------------------------------------

CASES_CREATED = Counter(
    "agent_cases_created_total",
    "Cases submitted to the agent, by how they were dispatched.",
    ["dispatch_mode"],  # "sync" | "async_queued"
)

STATE_TRANSITIONS = Counter(
    "agent_action_state_transitions_total",
    "Every state transition an action goes through.",
    ["from_state", "to_state"],
)

POLICY_DECISIONS = Counter(
    "agent_policy_decisions_total",
    "Outcome of the RBAC + risk policy gate for a proposed action.",
    ["decision"],  # "REJECT" | "APPROVAL_REQUIRED" | "ALLOW"
)

APPROVAL_DECISIONS = Counter(
    "agent_approval_decisions_total",
    "Human resolutions of an APPROVAL_REQUIRED action.",
    ["resolution"],  # "approved" | "rejected"
)

EXECUTIONS = Counter(
    "agent_tool_executions_total",
    "Tool calls executed after passing policy + idempotency checks.",
    ["tool_name", "outcome"],  # outcome: "SUCCEEDED" | "FAILED" | "RECONCILIATION_NEEDED"
)

IDEMPOTENCY_BLOCKS = Counter(
    "agent_idempotency_blocks_total",
    "Executions blocked because the same action id+tool was already claimed.",
)

CASE_DURATION_SECONDS = Histogram(
    "agent_case_duration_seconds",
    "Wall-clock time from CREATED to a terminal state, auto-approved path only "
    "(human approval latency is a separate, unbounded thing and would skew this).",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)

# --- Async queue (Phase 6) --------------------------------------------------

QUEUE_JOBS_ENQUEUED = Counter(
    "agent_queue_jobs_enqueued_total", "Jobs enqueued onto the ARQ task queue."
)
QUEUE_JOBS_COMPLETED = Counter(
    "agent_queue_jobs_completed_total",
    "Jobs the ARQ worker finished, by outcome.",
    ["outcome"],  # "ok" | "error"
)

# --- Effect Ledger / Saga reconciliation (Phase 3/6, ADR-0021) --------------

RECONCILIATION_EVENTS = Counter(
    "agent_reconciliation_events_total",
    "Outcomes of a Saga-pattern reconciliation sweep on a RECONCILIATION_NEEDED action.",
    ["outcome"],
    # outcome: "resumed_already_settled" | "compensated_succeeded" |
    #          "compensated_failed" | "still_ambiguous" | "escalated"
)


@contextmanager
def time_case_duration() -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        CASE_DURATION_SECONDS.observe(time.perf_counter() - start)


def render_latest() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
