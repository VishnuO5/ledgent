# ADR-0017: Real Input/Output JSON Schemas on Every MCP Tool

## Status
Accepted

## Context
The project plan's Phase 2 section is explicit: each MCP tool carries
"structured metadata per tool: `input_schema`, `output_schema`,
`risk_level`, `read/write`, `required_scope`, `PII_classification`,
`reversibility`," and "this metadata is what the policy gate reads in
Phase 4 — it's not decorative." Phases 0-6 built `ToolMetadata`
(`app/mcp/types.py`) with `risk_level`, `read_or_write`,
`required_scope`, `pii_classification`, and `reversible` — five of the
seven fields the plan named — but never actually added
`input_schema` / `output_schema`. The policy gate (ADR-0008) only ever
needed the other five, so this went unnoticed through four phases of
otherwise-thorough test coverage. It's a real, honest gap between the
plan and the code, caught while scoping Phase 7's contract-test
requirement — which has nothing to test against without it.

## Decision
`app/mcp/schemas.py` defines one Pydantic model per tool per direction
(`SalesforceGetAccountInput`/`Output`, `BillingIssueRefundInput`/`Output`,
etc.) and a `json_schema()` helper that calls `.model_json_schema()` on
it. `ToolMetadata` gains two new required fields,
`input_schema: dict[str, Any]` and `output_schema: dict[str, Any]`,
populated from those models in `app/mcp/tools.py`'s
`register_all_tools()`.

Critically, these are enforced, not just attached:
`ToolRegistry.call()` (`app/mcp/registry.py`) now runs
`jsonschema.validate()` against `input_schema` BEFORE invoking the
handler, and against `output_schema` on the handler's return value
before handing it back to the caller. A malformed call (missing field,
wrong type, an out-of-range value like a zero-cent refund) now fails
fast with a clear `ToolContractError` instead of either silently
passing through to Salesforce/billing, or failing several layers
downstream with a less legible error.

## Design Choices Worth Naming
- **Output models don't mirror every field the real system returns.**
  `SalesforceGetAccountOutput` only commits to `Id` and `Name` — a real
  Salesforce REST response includes an `attributes` block and every
  custom field on the org. The contract only promises what this
  project's own downstream code actually depends on, with
  `model_config = {"extra": "allow"}` so real extra fields are never
  rejected. Rejecting a real response for having *more* than promised
  would be the wrong kind of strictness.
- **Generated schemas, not hand-written ones.** `json_schema()` calls
  `.model_json_schema()` rather than a hand-maintained JSON Schema
  dict, so the schema can never silently drift from the Pydantic model
  it describes — there is exactly one source of truth per tool
  contract.
- **Validation errors are typed (`ToolContractError`), not bare
  `ValueError`/`jsonschema.ValidationError` leaking out of the
  registry** — callers (tests, and eventually a future API error
  handler) can catch this one specific type.

## Consequences
- `tests/test_mcp_contracts.py` (8 tests) is the contract tier the
  plan's Phase 7 section names — it did not exist before this ADR
  because there was nothing to test.
- `GET /v1/mcp/tools` now returns two additional, genuinely useful
  fields per tool: a caller (human or future agent) can see exactly
  what shape of call each tool expects without reading the source.
- Adding a new MCP tool going forward requires an `*Input`/`*Output`
  model pair — enforced implicitly by `ToolMetadata` requiring
  non-optional `input_schema`/`output_schema` fields at registration
  time, not by convention alone.
