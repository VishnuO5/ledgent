"""
Semantic effect keys (ADR-0021, closes the gap BENCHMARKS.md/the project
retro flagged: "Idempotency is UUID-based only, not semantic").

The original idempotency key was `idempotency:{action.id}:{tool}` --
scoped to one action, not to the real-world effect. Two different
AgentAction ids that both happen to propose "refund sub_1001 for 4999
cents" looked like two unrelated transactions and could both execute,
because the key never encoded *what the effect actually is*, only which
in-memory action object triggered it.

`build_effect_key` fixes that by deriving a stable, human-readable key
from the tool name and its semantically meaningful arguments — the same
refund proposed by two different actions (e.g. a retried case, or a
reconciliation-driven resume) now collides on the same key, which is
exactly the property idempotency and the effect ledger both need.

Tools with an obvious real-world identity get a hand-written, readable
key (`refund:sub_1001:4999`). Anything else falls back to a stable hash
of its sorted arguments — still semantic (same call, same key; different
call, different key), just not hand-tuned for readability. New write
tools should add a case here rather than silently falling into the
generic branch, the same way a new tool must add a schema in
app/mcp/schemas.py rather than silently skipping contract validation.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def build_effect_key(tool_name: str, tool_args: dict[str, Any]) -> str:
    if tool_name == "billing.issue_refund":
        subscription_id = tool_args.get("subscription_id", "unknown")
        amount_cents = tool_args.get("amount_cents", "unknown")
        return f"refund:{subscription_id}:{amount_cents}"

    if tool_name == "salesforce.update_account":
        account_id = tool_args.get("account_id", "unknown")
        fields = tool_args.get("fields", {})
        fields_fingerprint = hashlib.sha256(
            json.dumps(fields, sort_keys=True, default=str).encode()
        ).hexdigest()[:16]
        return f"sf_update:{account_id}:{fields_fingerprint}"

    # Generic fallback: still semantic (deterministic on args), just not
    # hand-labelled. Sorted keys + default=str keep it stable regardless
    # of dict ordering or non-JSON-native values.
    args_fingerprint = hashlib.sha256(
        json.dumps(tool_args, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    return f"{tool_name}:{args_fingerprint}"


def hash_payload(payload: Any) -> str:
    """SHA-256 of a canonical JSON encoding — used for both the Effect
    Ledger's request/response hashes and the Evidence Bundle's hashes,
    so both mechanisms show the same value for the same payload."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
