# ADR-0011: Regex-based PII tokenization before any LLM-bound context

**Status:** Accepted

## Context
The project plan requires PII to be masked before it reaches an LLM —
never sent raw. Phase 3's reasoning step is still rule-based (no real LLM
call exists yet), but the tokenization boundary needs to exist at the
correct point in the flow regardless of what reasoning turns into later:
right after context is gathered, before anything downstream treats it as
model input.

## Decision
`app/security/pii.py` implements a `PIITokenizer`: regex-based detection
of emails, phone numbers, and two-word capitalized names, replacing each
with a stable `[LABEL_N]` token. One tokenizer instance per action id
(`tokenize_for_session` / `detokenize_for_session`), so repeated mentions
of the same value map to the same token, and detokenization is only
possible with that specific session's mapping — i.e. inside the trusted
boundary that holds it.

`run_case` calls `tokenize_for_session` immediately after gathering
billing context, storing the result separately as `action.llm_context`
while the raw `action.context` remains internal-only.

## Alternatives Considered
- **A real NLP named-entity recognizer** (spaCy, a hosted PII-detection
  API) — meaningfully more accurate, especially for names, but adds a
  model dependency and inference cost not justified for this project's
  scope. This is a deliberate, documented scope limit, not an oversight.
- **No tokenization, just don't log raw PII** — insufficient: the
  requirement is specifically about what's sent *to the LLM*, not just
  what's logged.

## Trade-offs
The name regex (`[A-Z][a-z]+ [A-Z][a-z]+`) is a real, acknowledged
limitation: it misses names that don't fit that exact capitalization
pattern (single names, hyphenated names, non-Western name orders) and can
occasionally flag a non-name capitalized phrase as a false positive — for
example, "Contact John Smith" at the start of a sentence can match
"Contact John" before "Smith" is reached, since "Contact" is capitalized
purely by virtue of sentence position, not because it's part of a name.

A second false positive was caught during live Phase 5 testing: the phone
regex matched the date portion of an ISO 8601 timestamp
(`"2026-08-09T08:25:15Z"` → `"2026-08-09"` is digit-and-dash shaped enough
to match a loose phone pattern). Fixed by skipping tokenization entirely
on any full string value matching an ISO datetime pattern, since
structured system timestamps aren't free text worth scanning in the first
place. Regression-tested in `tests/test_security.py`.

These are stated plainly rather than presented as complete PII coverage —
if asked in an interview "does this catch every name, does it ever
misfire," the honest answer is "no, and here are two real examples of
each, one caught in testing and fixed."

## Consequences
Session mappings live in memory only and are lost on restart — acceptable
for now; Phase 6 would need to decide whether these mappings get
persisted (and if so, encrypted at rest, since the whole point is that
they hold real PII).
