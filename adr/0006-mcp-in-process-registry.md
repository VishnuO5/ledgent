# ADR-0006: In-process MCP tool registry, not a separate MCP transport server

**Status:** Accepted

## Context
MCP tools are conventionally exposed to an agent host over a transport
(stdio or SSE), so the agent and the tool server can run as separate
processes or even separate machines. This project's agent runs in the same
process as the tools it calls.

## Decision
Implement MCP tools as an in-process registry (`app/mcp/registry.py`) with
the same conceptual shape MCP defines — named tools, structured input,
risk/scope/PII/reversibility metadata — but callable directly by the
orchestrator without a stdio/SSE hop.

## Alternatives Considered
- **Official MCP SDK server** — evaluated directly (see below) and found to
  add real integration risk for this project's scope: the installed `mcp`
  PyPI package's current API doesn't match the classic FastMCP decorator
  pattern commonly documented, and shipping an unverified wrapper against
  a shifting SDK would be worse than not having it. This is a documented
  simplification, not an oversight.

## Trade-offs
An external MCP client (e.g. Claude Desktop) cannot connect to these tools
as written. If that becomes a real requirement, `app/mcp/server.py` can
wrap this same registry with a properly tested MCP transport later — the
metadata model doesn't need to change, only how it's exposed.

## Consequences
The policy gate (Phase 4) reads tool metadata directly from the registry
in-process, which keeps that integration simple and fast to test.
