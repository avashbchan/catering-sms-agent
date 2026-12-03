# Scope the lead-email transcript to the current conversation

## Context

`storage.get_full_transcript(phone_number)` returns every message ever exchanged with
a phone number, with no session concept — messages are a flat list keyed only by
`phone_number`. `app.py`'s `on_lead_submitted` uses this for two things: the
`OrderSummary` extraction pass (`order_extraction.extract_order_summary`) and the PDF
transcript attached to the staff lead email (`email_sender.send_lead_email`).

For a repeat customer, this means a *new* lead's email/extraction includes every past
conversation too — old event details bleed into the current lead's transcript and,
worse, into the structured order summary a staff member reads to act on the lead.

Decided fix: scope the transcript to messages **since the customer's last submitted
lead** (not a time-gap heuristic — ties the boundary to an actual business event that
already exists in the data). If there's no prior lead for that number, fall back to
their full history (nothing to exclude). This only changes what feeds the lead
email/extraction; `storage.get_recent_history` (the LLM's per-turn conversational
context, trimmed to the last 12 messages) is explicitly untouched per an earlier call
to leave it alone.

## Implementation

**`storage.py`** — add a new function alongside the existing `get_full_transcript`
(leave that one as-is; it's still a valid "entire history" query if anything else ever
needs it):

```python
def get_transcript_since_last_lead(phone_number: str) -> list[dict]:
    """Messages since this phone number's last submitted lead, oldest first.
    Falls back to the full history if no prior lead exists (nothing to exclude).
    Used for the lead email / order-summary extraction so a repeat customer's old
    conversation doesn't bleed into a new lead - unlike get_recent_history (LLM
    context), which intentionally ignores lead boundaries.
    """
    with _cursor() as cur:
        cur.execute(
            "SELECT created_at FROM order_summaries WHERE phone_number = ? ORDER BY id DESC LIMIT 1",
            (phone_number,),
        )
        last_lead = cur.fetchone()

        if last_lead is None:
            cur.execute(
                "SELECT role, content FROM messages WHERE phone_number = ? ORDER BY id ASC",
                (phone_number,),
            )
        else:
            cur.execute(
                "SELECT role, content FROM messages WHERE phone_number = ? AND created_at > ? ORDER BY id ASC",
                (phone_number, last_lead["created_at"]),
            )
        return [{"role": row["role"], "content": row["content"]} for row in cur.fetchall()]
```

Both `messages.created_at` and `order_summaries.created_at` are ISO-8601 UTC strings
from the same `datetime.now(timezone.utc).isoformat()` call pattern, so a plain string
comparison (`>`) sorts correctly — no schema change or migration needed, and the
existing `idx_order_summaries_phone` / `idx_messages_phone` indexes already cover both
queries.

**`app.py`** — swap the one call site (line 89), keeping it in the same position
(before `storage.add_order_summary` runs on line 96, so this lead's own summary can't
count as its own boundary):

```python
transcript = storage.get_transcript_since_last_lead(from_number)
```

That's the only call site for `get_full_transcript` in the codebase (verified via
grep), so this fixes both the PDF attachment and the `OrderSummary` extraction
together, since they're fed from the same variable.

## Verification

1. `python3 -c "from dotenv import load_dotenv; load_dotenv(override=True); import app, storage, order_extraction, email_sender"` — confirm no import errors.
2. Live test via the Flask test client (same pattern used earlier this session):
   - Run a full conversation for a phone number through to a submitted lead (real
     Azure + SMTP calls) — confirm the email/PDF transcript covers just that
     conversation.
   - Send a second, unrelated conversation from the **same** phone number through to
     a second submitted lead — confirm this second email's transcript/PDF starts
     fresh (only the second conversation), not the first one appended.
3. Query `order_summaries` in the test SQLite DB directly to confirm two rows exist
   (one per lead) and inspect `get_transcript_since_last_lead` output directly for
   both leads to eyeball the boundary.
