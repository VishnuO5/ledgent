# ADR-0020: Salesforce JWT Bearer flow, password flow demoted to local-dev fallback

**Status:** Accepted

## Context
The project originally authenticated to Salesforce using the username-password
OAuth flow (`app/integrations/salesforce.py`), which requires storing a raw
password + security token as long-lived secrets (`SF_PASSWORD`,
`SF_SECURITY_TOKEN`). That was flagged in earlier planning as a deliberate
simplification, not a final state — this ADR is that follow-through.

Storing a raw, long-lived password is exactly the anti-pattern the
non-human-identity (NHI) security field has been raising as a top 2026
enterprise risk: static, long-lived machine credentials are the single
biggest driver of NHI-related incidents, and they're indistinguishable from
a leaked secret if the `.env` file or environment ever leaks.

## Decision
Authenticate via the **JWT Bearer flow** by default:

1. Generate an RSA keypair and a self-signed certificate.
2. Upload the certificate to the Connected App (Setup > App Manager > Edit
   > "Use digital signatures").
3. Configure `SF_PRIVATE_KEY` (inline PEM) or `SF_PRIVATE_KEY_FILE` (path to
   a mounted secret, e.g. Secret Manager in production) — never a password.
4. `get_salesforce_client()` detects the private key automatically and uses
   it; no password is read, stored, or transmitted in this path.

The username-password flow is kept as an **explicit, logged fallback only**
for a fresh local clone before a Connected App certificate has been set up.
Every time it's used, `get_salesforce_client()` logs a visible warning
naming it as a local-dev-only path — it is never silently relied on.

## Consequences
- No long-lived password ever needs to exist in `.env`, CI secrets, or a
  deployed environment's config once the certificate is set up.
- Slightly more setup friction for a first-time local run (needs a keypair)
  — mitigated by keeping the password fallback for that one case.
- `tests/test_salesforce.py` is unaffected: it mocks `get_salesforce_client`
  entirely and never exercises either real auth path.

## Alternatives Considered
- **Keep password flow as primary** — rejected; it's the exact pattern
  current NHI security guidance (OWASP NHI Top 10, SPIFFE/SPIRE) identifies
  as high-risk for machine identities, and it was already flagged as a gap
  to close, not a permanent design choice.
- **Require JWT with no fallback** — rejected for this project's scope; it
  would block a first-time local clone from running at all before the
  developer has set up a Connected App certificate, which is a worse
  onboarding experience than a clearly-logged, clearly-temporary fallback.
