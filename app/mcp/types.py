"""
Structured metadata attached to every MCP tool. This is what the Phase 4
policy gate reads to decide ALLOW / APPROVAL_REQUIRED / REJECT — it is not
decorative documentation (see ADR-0005).
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ReadWrite(str, Enum):
    READ = "read"
    WRITE = "write"


class PIIClassification(str, Enum):
    NONE = "none"
    CONTAINS_PII = "contains_pii"


class ToolMetadata(BaseModel):
    name: str
    description: str
    risk_level: RiskLevel
    read_or_write: ReadWrite
    required_scope: str
    pii_classification: PIIClassification
    reversible: bool
    # Phase 7 (app/mcp/schemas.py, ADR-0017): real JSON Schema for this
    # tool's call args and return value, generated from a Pydantic model
    # rather than hand-written — one source of truth, and it can never
    # silently drift from the model it was generated from. Every field
    # above this one was already load-bearing for the Phase 4 policy
    # gate; these two are load-bearing for app/mcp/registry.py's
    # ToolRegistry.call(), which validates against them on every call
    # (see registry.py) rather than leaving them as advertised-but-
    # unchecked documentation.
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
