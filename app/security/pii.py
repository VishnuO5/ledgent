"""
Lightweight PII tokenization: masks emails, phone numbers, and names in a
dict of values before that data is allowed to reach an LLM, and can
reverse the substitution afterward inside the trusted boundary.

Honest scope limit: this uses simple regex heuristics, not a full NLP
named-entity recognizer. The name pattern in particular will miss real
names that don't fit "Capitalized Word, Capitalized Word" and will
occasionally flag non-name capitalized phrases. That trade-off is
documented in ADR-0011 rather than presented as complete PII coverage.
"""

from __future__ import annotations

import re
from typing import Any

_EMAIL_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9.-]+")
_PHONE_RE = re.compile(r"\+?\d[\d\-\s]{7,}\d")
_NAME_RE = re.compile(r"\b[A-Z][a-z]+\s[A-Z][a-z]+\b")
# Structured system timestamps (e.g. "2026-08-09T08:25:15Z") are not free
# text and shouldn't be scanned at all — otherwise the phone regex above
# will happily match the "2026-08-09" portion as a phone number. Caught
# live during Phase 5 testing, not a hypothetical edge case.
_ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


class PIITokenizer:
    """
    One tokenizer instance per session (typically one per agent action),
    so the same real value always maps to the same token within that
    session, and the mapping can only be reversed by code that holds this
    specific instance — i.e. inside the trusted boundary.
    """

    def __init__(self) -> None:
        self._token_to_value: dict[str, str] = {}
        self._value_to_token: dict[str, str] = {}
        self._counters: dict[str, int] = {"EMAIL": 0, "PHONE": 0, "NAME": 0}

    def _tokenize_match(self, value: str, label: str) -> str:
        if value in self._value_to_token:
            return self._value_to_token[value]
        self._counters[label] += 1
        token = f"[{label}_{self._counters[label]}]"
        self._value_to_token[value] = token
        self._token_to_value[token] = value
        return token

    def tokenize_text(self, text: str) -> str:
        text = _EMAIL_RE.sub(lambda m: self._tokenize_match(m.group(0), "EMAIL"), text)
        text = _PHONE_RE.sub(lambda m: self._tokenize_match(m.group(0), "PHONE"), text)
        text = _NAME_RE.sub(lambda m: self._tokenize_match(m.group(0), "NAME"), text)
        return text

    def tokenize(self, data: dict[str, Any]) -> dict[str, Any]:
        """Recursively tokenizes every string value in a dict (including
        nested dicts and lists), leaving non-string values untouched."""
        return {k: self._tokenize_value(v) for k, v in data.items()}

    def _tokenize_value(self, value: Any) -> Any:
        if isinstance(value, str):
            if _ISO_DATETIME_RE.match(value):
                return value
            return self.tokenize_text(value)
        if isinstance(value, dict):
            return {k: self._tokenize_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._tokenize_value(v) for v in value]
        return value

    def detokenize_text(self, text: str) -> str:
        for token, value in self._token_to_value.items():
            text = text.replace(token, value)
        return text


# One tokenizer per action id, so the same PII value in a given case always
# maps to the same token, and the mapping lives only as long as the
# process (a documented placeholder — Phase 6 would persist this alongside
# the rest of an action's audit trail, encrypted at rest).
_sessions: dict[str, PIITokenizer] = {}


def get_tokenizer(session_id: str) -> PIITokenizer:
    if session_id not in _sessions:
        _sessions[session_id] = PIITokenizer()
    return _sessions[session_id]


def tokenize_for_session(session_id: str, data: dict[str, Any]) -> dict[str, Any]:
    return get_tokenizer(session_id).tokenize(data)


def detokenize_for_session(session_id: str, text: str) -> str:
    return get_tokenizer(session_id).detokenize_text(text)
