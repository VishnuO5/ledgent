# ADR-0022: Agent Identity & Credential Lifecycle

## Status
Accepted

## Context
This project's RBAC layer (ADR-0008) models *human caller roles*
(Admin/Approver/Agent/Read-Only) passed explicitly into each request —
it has never modeled the agent process itself as having an identity
distinct from "the gateway." In production terms, the gateway
authenticates to Salesforce and the billing service as one shared
credential, for every logical agent behavior it performs. That is
exactly the non-human-identity anti-pattern the wider industry is
currently treating as a serious, board-level problem: static,
long-lived, over-scoped service credentials that outnumber human
identities and, when compromised, grant far more than the one behavior
that was actually compromised.

This project's own `sf_password` config field was already flagged in
its own comments as a documented local-dev-only fallback (ADR-0006)
precisely because a stored username/password is the anti-pattern in
question — this ADR is the credential-lifecycle discipline that anti-
pattern note was always pointing at.

## Decision
A new `app/identity/` module, independent of the human-facing RBAC
layer, modeling per-agent (not per-human) credentials:

- **One active credential per agent name** (`AgentIdentityRecord`,
  primary-keyed on `agent_name`), not an append-only table. Issuing a
  new credential for an agent overwrites its row — this IS the
  enforcement mechanism for "nothing lives longer than its stated TTL":
  a previous token stops verifying the moment a new one is issued, even
  if its own embedded expiry claim hasn't yet passed, because
  verification checks the row's current `token_id`, not just the
  token's self-reported expiry (`tests/test_identity.py::
  test_reissuing_invalidates_the_previous_token`).
- **HMAC-signed tokens** (`app/identity/tokens.py`), not a JWT library.
  This project already trusts HMAC-SHA256 with constant-time comparison
  for a structurally identical problem — approval-callback signatures
  (ADR-0010) — so reusing that primitive is the smaller, better-
  understood dependency footprint for what this project can actually
  demonstrate, rather than adding a second cryptographic library for a
  shape of problem it already has one for. `identity_token_secret` is a
  **separate** config value from `hmac_secret` specifically so a
  signature valid for one purpose can never be mistaken as valid for
  the other.
- **Scope, TTL, issued-at, expires-at, last-used-at, revoked**, tracked
  per credential and enforced in code (`IdentityStore.verify()`), not
  left as policy someone has to remember to check.
- **Staleness detection** (`IdentityStore.list_identities()`): flags a
  credential that is valid but has never been used since issuance past
  a configurable age — the concrete, honest version of "overprivileged
  or stale," computed from real fields on the record, not an inferred
  score.

## What This Explicitly Is Not
This is **not** a claim to have built SPIFFE/SPIRE. Real workload
identity attestation issues short-lived X.509 certificates (SVIDs) via
mTLS based on verifiable workload attestation — a certificate authority
and an attestation mechanism this project does not have. What this ADR
delivers is the one property achievable without that infrastructure: a
per-agent, short-lived, scope-bound, explicitly revocable credential
with an enforced lifecycle, in place of one shared, effectively
permanent gateway credential. Say that distinction plainly rather than
overclaiming "SPIFFE" — the honest, scoped claim is the stronger
interview answer.

Also explicitly out of this batch: binding individual MCP tool calls to
a specific agent's granted scope (so a compromised agent's calls are
constrained to only what it was issued). That is Phase 2's
"identity-bound calls" work, which depends on this module existing
first and is intentionally not included here — this ADR ships the
credential lifecycle itself, fully working and tested, as the
foundation that work will sit on. Likewise, no `/admin/identities` HTTP
endpoint is added in this batch; `IdentityStore.list_identities()` is
ready for one, but exposing it is Phase 9/dashboard work.

## Consequences
- `tests/test_identity.py` covers issue/verify round-trip, expiry,
  reissue-invalidates-previous-token, revocation, required-scope
  enforcement, tamper detection, and staleness flagging — ten tests, all
  against the real HMAC + DB path, no mocking of the mechanism itself.
- Shares the audit database (ADR-0013) via the same `Base`, the same
  pattern `app/ledger/models.py` uses (ADR-0021) — one Postgres
  instance in production, not a second connection to manage.
- No change to the existing RBAC layer (ADR-0008) or any existing test
  — this is a new, additive capability, not a modification of how human
  caller roles are checked today.
