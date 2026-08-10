# ADR-0025: MCP trust boundary — schema pinning, response inspection, identity-bound calls

**Status:** Accepted

## Context
In May 2026, security researchers disclosed a systemic class of
vulnerability across MCP implementations (Python, TypeScript, Java, Rust):
tool descriptions/schemas are reviewed once, at connect-time, but tool
*responses* flow straight into agent/LLM context on every call with no
equivalent runtime check. A compromised or malicious tool can embed
imperative instructions in an otherwise schema-valid response, and an
agent's reasoning step treats that text as trusted input — potentially
calling restricted tools or leaking data. The same research names identity
binding, tool allowlisting, runtime monitoring, and human-in-the-loop
checkpoints as the current best-practice defense-in-depth stack.

`app/mcp/registry.py` already validates every call's `kwargs` against a
tool's `input_schema` and every result against its `output_schema` (ADR-
0017). That's real contract enforcement, but it isn't the same defense as
the one above: a schema doesn't know English. A tool response can be
perfectly shaped and still carry an embedded instruction override in a
string field. Closing that specific gap — the "reviewed once, trusted
forever" channel — is this ADR's job.

## Decision
Add `app/mcp/security.py` as the trust-boundary module, and wire its three
mechanisms into `ToolRegistry.call()` — the same single choke point every
tool call already passed through for contract validation:

**1. Schema pinning.** `compute_schema_hash()` hashes a tool's
`(input_schema, output_schema)` pair at registration time
(`ToolRegistry.register()` now stores this on `RegisteredTool.schema_hash`).
Before every call, `verify_schema_hash()` re-hashes the tool's
currently-attached schema and compares it to the pinned value, raising
`SchemaTamperError` on mismatch. This project's registry is in-process, so
nothing mutates a schema today — the point is proving the mechanism at the
exact choke point a real external MCP client would need it: re-verifying a
remote server's schema on every call, not trusting it once at connect-time.

**2. Response inspection.** `scan_response_for_injection()` recursively
walks every string value in a tool's raw result and checks it against a
small, readable set of imperative-instruction patterns (e.g. "ignore
previous instructions", "new instructions:", "you must now call") before
the result is validated against its output contract or returned to the
caller. Matches raise `ToolResponsePoisoningError`. This is explicitly
scoped as a heuristic classifier, not a solved problem — the same
disclosure this ADR responds to notes that client-side response scanning
is largely underbuilt across major MCP clients right now, so a working (if
imperfect) version is a genuine differentiator, and pretending otherwise
would misrepresent what a regex-based classifier can actually catch.

**3. Identity-bound calls.** `ToolRegistry.call()` gains an optional
`agent_identity: str | None` parameter. When provided, `check_agent_scope()`
looks up that identity's granted scopes (a static table in
`app/mcp/security.py`: `salesforce-agent`, `billing-agent`,
`notification-agent`) and rejects the call with `ToolAccessDeniedError` if
the tool's `required_scope` isn't in that set — independent of, and in
addition to, the human-facing RBAC check `app/policy/engine.py` already
runs before `execute_action` ever calls the registry. `app/agent/
orchestrator.py` derives the calling identity from the tool's namespace via
`agent_identity_for_tool()` (e.g. `billing.issue_refund` → `billing-agent`)
and passes it on every `registry.call()`.

This is a **deliberate stand-in** for Phase 5's full per-agent credential
lifecycle (issued-at/expires-at/scope/last-used tracking, short-lived
tokens, `/admin/identities`). Here it's a static scope table derived from
tool naming, not a credential store — that simplification is stated here
rather than left implicit, so it isn't mistaken for the real thing.

## Consequences
- Every tool call now runs through four checks in order: schema-hash
  re-verification → identity scope check → input contract validation →
  (handler runs) → response injection scan → output contract validation.
  All four are fail-closed: any failure raises before the next step runs.
- `agent_identity` is optional and defaults to `None` (no identity check
  performed) — existing call sites and tests that don't pass it keep
  working exactly as before this ADR; only `app/agent/orchestrator.py` was
  updated to pass it on every call.
- `tests/test_mcp_trust_boundary.py` covers all three mechanisms directly
  (unit-level against `app/mcp/security.py`) and through the real
  `registry.call()` path (schema tamper via a corrupted pinned hash,
  poisoned response via a mocked HTTP body, scope denial via a
  deliberately mismatched agent identity).
- Security-relevant rejections are logged via structured `logger.warning`
  calls with an explicit `security_event` field
  (`schema_tamper` / `tool_response_poisoning` / `agent_scope_denied` /
  `unknown_agent_identity`), so they're greppable today even before
  Phase 6's Evidence Bundle gives them a proper audit-trail home.

## Alternatives Considered
- **Build the full Phase 5 credential lifecycle now, to make identity
  binding "real" instead of a static table** — rejected for Phase 2;
  that's explicitly Phase 5's scope (issued-at/expires-at/TTL enforcement,
  `/admin/identities`), and pulling it forward here would blur the two
  phases' boundaries the same way the project's own planning discussion
  already warned against ("half-finished ambition reads as less credible
  than finished scope").
- **Use a general-purpose prompt-injection detection library instead of a
  hand-written pattern set** — rejected for this project's scope; the
  point made in "Decision" above is that this is deliberately a small,
  readable, honestly-scoped heuristic, not a claim of solving the open
  research problem. A dependency that claims to solve it fully would be a
  less honest claim, not a better one.
- **Reject unknown agent identities silently (fail open) rather than
  raising** — rejected; fail-closed matches this project's existing design
  goal ("failures land in a known state, never a silent pass-through") and
  every other security check in this codebase (HMAC verification,
  idempotency, RBAC) already fails closed.
