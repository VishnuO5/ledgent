# ADR-0001: Use FastAPI as the web framework

**Status:** Accepted

## Context
Ledgent needs an async-friendly Python web framework to handle agent
orchestration calls, MCP tool invocations, and Salesforce/billing
integrations concurrently without blocking on I/O.

## Decision
Use FastAPI.

## Alternatives Considered
- **Flask** — mature and simple, but sync-first; would require extra work
  (e.g. Flask-async extensions) to handle concurrent I/O cleanly.
- **Django** — too heavy for this project's scope; brings an ORM, admin
  panel, and templating system we don't need.

## Trade-offs
FastAPI has a smaller ecosystem than Django for things like admin tooling,
but that's not a requirement here.

## Consequences
Pydantic (already required for MCP tool schemas) is a natural fit alongside
FastAPI's own use of Pydantic for request/response models.
