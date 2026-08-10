# ADR-0012: ARQ + Redis for Async Case Execution

## Status
Accepted (Phase 6)

## Context
Through Phase 5, `POST /v1/agent/cases` ran the entire agent flow —
context gathering, PII tokenization, reasoning, policy evaluation, and
(if auto-approved) the actual tool call — inline, inside the request
handler. That's fine for a demo with a mocked billing service that
responds in milliseconds. It is not fine for a real deployment: a real
Salesforce call, a real third-party API, or a real LLM call can each
take seconds, and a client (or an upstream load balancer with its own
timeout) should not have to hold a connection open for the slowest step
in a multi-step agent workflow. The project plan calls this out
explicitly in Phase 6: "long-running agent/tool workflows go through ARQ
+ Redis, not a blocking FastAPI request."

## Decision
`POST /v1/agent/cases` now enqueues a job (`run_case_task`) onto an ARQ
queue backed by Redis and returns `202 Accepted` with the action id
immediately. A separate worker process (`arq
app.queue.worker_settings.WorkerSettings`) picks the job up and runs the
real, synchronous `orchestrator.run_case()` on a worker thread (via
`asyncio.to_thread`, so the worker's own event loop stays free to pick
up other jobs concurrently). The client polls `GET
/v1/agent/cases/{action_id}` for the result. `POST
/v1/agent/cases/sync` is kept alongside it, unchanged, for local
testing/demos that want a single blocking round trip.

**Why ARQ over Celery or RQ:** the project's stack is already
async-first (FastAPI, httpx) and already depends on Redis for
idempotency (ADR-0009) — ARQ is Redis-native, `asyncio`-native, and adds
one dependency rather than Celery's broker abstraction plus a result
backend plus (usually) a separate serialization concern. For a
single-worker-type, single-queue workload like this project's, that
extra generality buys nothing.

**Why not just `BackgroundTasks`:** FastAPI's `BackgroundTasks` runs in
the same process as the API server, so it doesn't survive a server
restart, doesn't distribute across multiple worker processes/machines,
and gives no visibility into what's queued vs. running vs. done. ARQ's
job gets picked up by whichever worker is free, survives worker restarts
if `keep_result` is set, and is inspectable via Redis directly if
needed.

## Consequences
- **Real, not simulated.** This is verified end to end in
  `tests/test_queue.py` and `tests/test_api_async_flow.py`: a real
  `arq.worker.Worker` picks a real job off a real (fakeredis-backed)
  queue and runs the real orchestrator, not a stub.
- **The API process and the worker process are genuinely separate
  processes in production.** That single fact is what forced Phase 6's
  other real design decision: `app/agent/store.py`'s in-memory dict
  cannot be the source of truth for action state anymore, because a
  `GET /v1/agent/cases/{id}` request might land on the API process while
  the case is being processed by a *different* worker process that has
  never heard of that in-memory dict. See ADR-0013 for how the audit DB
  became that shared source of truth.
- **A real sandbox limitation, found and documented, not hidden:** ARQ's
  worker calls Redis `INFO` on startup for its log banner, and
  `fakeredis`'s async server doesn't implement that command. The test
  suite patches that one logging call to a no-op (see
  `tests/test_queue.py`'s docstring) — this sandbox has no Redis binary
  at all, so fakeredis stands in for Redis here exactly as it already
  does for idempotency (ADR-0009), and this is the one seam where that
  stand-in isn't a perfect match for the real thing.
- **What's still simplified, on purpose:** only `run_case` is queued.
  Approval resolution (`POST /v1/approvals/{id}/approve`) stays
  synchronous, because it's a single fast tool call gated by an already-
  completed policy check — queuing it would add latency and complexity
  for no real benefit at this project's scale.
