# ADR-0010: HMAC-SHA256 verification on approval callbacks

**Status:** Accepted

## Context
Phase 4's approval endpoints trusted whatever `resolver_role` was in the
request body, checked only against RBAC. That's fine for role
*authorization* but says nothing about *authentication* — anyone who can
reach the endpoint can claim to be an Admin. A real approval callback (a
Slack button, an email link, an internal ops tool) needs to prove the
request actually originated from something holding a shared secret, not
just assert a role.

## Decision
Sign approval callback bodies with HMAC-SHA256 using a shared secret
(`HMAC_SECRET`), and verify that signature — via `hmac.compare_digest`,
not `==` — before the request body is even parsed as JSON. An invalid or
missing signature returns 401 before any policy or role logic runs.

## Alternatives Considered
- **mTLS between the approval source and this service** — stronger, but
  significant operational overhead (certificate issuance/rotation) not
  justified for a project at this scale; HMAC over a shared secret is the
  standard pattern for exactly this kind of webhook (Stripe, GitHub, and
  Slack all use HMAC-signed webhooks for the same reason).
- **Plain `==` comparison of signatures** — rejected specifically because
  it's vulnerable to a timing attack: it returns as soon as it finds a
  mismatched byte, which leaks how many leading bytes were correct.
  `hmac.compare_digest` runs in constant time regardless of where the
  mismatch is.

## Trade-offs
A single shared secret means anything holding it can forge a valid
approval. A real production system would likely use per-integration
secrets or move to signed JWTs with expiry; documented as a reasonable
next step, not built here.

## Consequences
`app/security/hmac_verify.py` is used only by the two approval endpoints
in `app/main.py` — creating a case does not require a signature, since
that's an internal system call, not a callback from an external approval
source. `tests/test_api_approvals.py` verifies both the missing-header
and invalid-signature cases return the expected 4xx before any action
state changes.
