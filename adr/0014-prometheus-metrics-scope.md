# ADR-0014: Prometheus Metrics — Scope Deliberately Narrow

## Status
Accepted (Phase 6)

## Context
Phase 6 of the project plan asks for "basic structured logging + a
`/metrics` endpoint (Prometheus format) — no full OTel/Tempo stack;
that's explicitly out of scope for this build and stated as such."
Section 8 of the plan repeats this exclusion explicitly: "Full
OpenTelemetry + Tempo distributed tracing" is on the list of things
removed, not deferred.

## Decision
`GET /metrics` (via `prometheus_client.generate_latest`) exposes:

- `agent_cases_created_total{dispatch_mode}` — sync vs. async-queued.
- `agent_action_state_transitions_total{from_state,to_state}` — every
  transition, mirroring the audit log's completeness at the metrics
  layer.
- `agent_policy_decisions_total{decision}` — REJECT / APPROVAL_REQUIRED
  / ALLOW counts.
- `agent_approval_decisions_total{resolution}` — human approve/reject
  counts.
- `agent_tool_executions_total{tool_name,outcome}` — SUCCEEDED/FAILED
  per tool.
- `agent_idempotency_blocks_total` — how often the Redis idempotency
  guard (ADR-0009) actually fired.
- `agent_case_duration_seconds` — a histogram of CREATED-to-terminal
  wall-clock time on the auto-approved path (human approval latency is
  excluded on purpose — it's unbounded and would make the histogram
  meaningless).
- `agent_queue_jobs_enqueued_total` / `agent_queue_jobs_completed_total`
  — Phase 6 queue throughput.

All wired from the same two choke points already doing the equivalent
work for the audit log: `_transition()` and `execute_action()` in
`app/agent/orchestrator.py`.

## Consequences
- **No tracing, no spans, no distributed context propagation.** A
  reviewer asking "why is this slow" gets an aggregate histogram, not a
  flame graph. That's the honest, stated trade-off — this project claims
  counters and one histogram, not observability parity with a real
  OTel/Tempo deployment.
- **No dependency beyond `prometheus_client`.** No exporter sidecar, no
  push-gateway — `/metrics` is scraped directly, which is sufficient for
  a single Render web service and matches the project's "no
  infrastructure beyond what the scale actually needs" stance already
  applied to hosting (no Kubernetes) and messaging (no Kafka).
- **What'd change first at real scale:** per-tenant/per-role cardinality
  on the label sets above would need watching (Prometheus label
  cardinality is a classic footgun), and case duration would need
  splitting by outcome, not just measured on the happy path. Worth
  naming as "what I'd add next," consistent with how this project treats
  every other deliberately-out-of-scope idea.
