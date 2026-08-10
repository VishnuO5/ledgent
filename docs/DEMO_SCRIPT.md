# Demo Video Script (60-90 seconds)

Goal: show the one thing this project is actually about — an agent
proposes a write, gets stopped by policy, a human approves it through a
verified channel, and the whole thing is provably safe to retry and fully
auditable after the fact. Not a feature tour. One story, start to finish.

Screen recording + voiceover (or on-screen captions if recording without
audio) — either works. Terminal + browser split-screen, or terminal only
with `curl | jq` for readable JSON. No slides.

---

## Shot list

**[0:00-0:08] Cold open — the problem, one line, on screen**

Terminal or title card:
> "An AI agent that can issue refunds needs more than an API key."

Cut straight to a terminal prompt. No logo screen, no intro music beat —
every second here is a second not spent showing the thing working.

**[0:08-0:20] The agent proposes a risky action**

```bash
curl -X POST localhost:8000/v1/agent/cases/sync \
  -H "Content-Type: application/json" \
  -d '{"case_id":"demo-1","subscription_id":"sub_1002","caller_role":"agent"}'
```

Response on screen, highlight the key field:
```json
{"status": "APPROVAL_REQUIRED", "action_id": "...", ...}
```

Voiceover / caption: *"The agent looked at a cancelled subscription,
decided to issue a refund — and the policy gate stopped it. Refunds are
high-risk, so this needs a human."*

**[0:20-0:32] An unauthorized approval attempt fails**

```bash
curl -X POST localhost:8000/v1/approvals/{action_id}/approve \
  -H "Content-Type: application/json" \
  -d '{"resolver_role":"read_only"}'
```

Show the `403 Forbidden`.

Caption: *"Not just any human — RBAC enforces who's allowed to approve."*

**[0:32-0:50] A real admin approves it, HMAC-verified**

```bash
curl -X POST localhost:8000/v1/approvals/{action_id}/approve \
  -H "Content-Type: application/json" \
  -H "X-Signature: <computed HMAC>" \
  -d '{"resolver_role":"admin"}'
```

Show the `200` with a real refund ID from the billing service.

Caption: *"An admin approves — HMAC-SHA256-signed, so the callback itself
can't be forged or spoofed."*

**[0:50-1:02] Replay the exact same signed request**

Re-run the identical `curl` command from the previous step, unmodified.

Show it now returns `403` / blocked, not a second refund.

Caption: *"Replay the same signed approval — blocked. One refund, not
two, no matter how many times this fires."*

**[1:02-1:15] The audit trail**

```bash
curl localhost:8000/v1/audit/{action_id} | jq
```

Scroll through the JSON timeline on screen — `PROPOSED` →
`APPROVAL_REQUIRED` → `APPROVED` → `EXECUTING` → `SUCCEEDED`, each with a
timestamp.

Caption: *"Every step, in order, reconstructable after the fact — this is
what a reviewer sees."*

**[1:15-1:25] Close — what's actually running**

Quick cut to `pytest -v` scrolling (sped up 4-8x) ending on
`81 passed`, then a 2-second flash of the CI pipeline green on GitHub
Actions.

Caption: *"90 tests, a real adversarial suite, and a CI pipeline that
gates every deploy on all of it passing."*

**[1:25-1:30] End card**

Text on screen only, no voiceover:
```
Ledgent
github.com/<you>/ledgent
```

---

## Recording notes

- **Pre-seed the demo state before recording.** Run through the whole
  flow once un-recorded first to confirm `sub_1002` is in a
  `CANCELLED` state and hasn't already been refunded by a previous take —
  `billing_service`'s in-memory store resets on restart, so restart it
  fresh right before the real take.
- **Compute the HMAC signature ahead of time**, don't fumble with
  `python -c "..."` on camera — have it in your shell history or a
  pre-written snippet, paste it in.
- **Use `jq`** for the audit timeline output — raw unformatted JSON reads
  poorly on screen at video resolution.
- **Cut dead air aggressively.** Every `curl` above should appear on
  screen already typed (or typed at 2-3x normal speed in editing) —
  nobody needs to watch you type a URL.
- If recording without voiceover, captions should appear *before* the
  command runs, not after — the viewer needs to know what they're about
  to see, not read an explanation after it's already scrolled past.
- Total runtime target is 60-90s **including** the end card. If the full
  shot list runs long, the first cut to make is the unauthorized-approval
  step (0:20-0:32) — it's a good beat but the forged/replayed-signature
  moment at 0:50 carries more of the "this is actually secure" weight on
  its own.
