"""
HMAC-SHA256 signing and verification for approval callbacks. This models a
real webhook security pattern: whoever resolves an approval (a Slack
approval button, an email link, an internal ops tool) signs the request
body with a shared secret, and we verify that signature before trusting
the payload at all — proving the request came from something that holds
the secret, not just checking the claimed role.
"""

from __future__ import annotations

import hashlib
import hmac

from app.config import settings


def sign_payload(payload: bytes) -> str:
    return hmac.new(settings.hmac_secret.encode(), payload, hashlib.sha256).hexdigest()


def verify_signature(payload: bytes, signature: str) -> bool:
    """Constant-time comparison — a plain == would leak timing information
    about how many leading bytes matched, which is exactly what an
    attacker probing for a valid signature would exploit."""
    expected = sign_payload(payload)
    return hmac.compare_digest(expected, signature)
