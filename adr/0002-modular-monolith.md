# ADR-0002: Modular monolith over microservices

**Status:** Accepted

## Context
The system has a handful of responsibilities: API gateway, agent
orchestration, policy evaluation, and integration calls. Splitting these
into separate deployed services adds operational complexity (service
discovery, network calls, distributed tracing) that isn't justified at this
project's scale.

## Decision
Build Ledgent as a single FastAPI application with clearly separated
internal modules (`app/integrations`, `app/policy`, `app/agents`, etc.),
plus one genuinely separate service — the billing service — because it
represents a real third-party system, not an internal component.

## Alternatives Considered
- **Full microservices** — one service per responsibility. Rejected: adds
  distributed-systems complexity (network failures between internal
  services, service discovery) without a corresponding benefit at this
  scale.

## Trade-offs
If the project later needs independent scaling of, say, the agent
orchestrator vs. the policy gate, this would need revisiting.

## Consequences
Deployment stays simple: one container for the main app, one for the
billing service.
