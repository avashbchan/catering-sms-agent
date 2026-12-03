"""
Code-level SMS length and character guard, applied to every assistant reply
before it is sent (see llm.finalize_reply).

The system prompt asks for short, plain-ASCII replies, but the model doesn't
always comply. This module enforces it:

  1. sanitize_sms(): deterministic cleanup - curly quotes -> straight, em/en
     dashes -> hyphen, markdown bold/headers removed, any other non-ASCII
     dropped. Matters for cost as well as looks: a single non-GSM character
     (e.g. a curly apostrophe) switches the WHOLE message to UCS-2 encoding,
     where an SMS segment holds 70 characters instead of 160, roughly doubling
     the segments Twilio bills.
  2. needs_shortening(): flags replies over SMS_SOFT_LIMIT characters - EXCEPT
     the order read-back (LEAD CAPTURE step 2), which legitimately restates
     every detail and is deliberately left at full length.
  3. shorten_reply(): one extra model call that rewrites an over-long reply,
     only when needs_shortening() says so. Any failure falls back to the
     sanitized original - the guard must never cost the customer a reply.
"""
import logging
import re
import unicodedata

logger = logging.getLogger(__name__)

# ~2 concatenated GSM-7 segments (153 chars each). The prompt asks for <300 so
# compliant replies never trigger a rewrite.
SMS_SOFT_LIMIT = 320

_CHAR_MAP = {
    "‘": "'", "’": "'", "‚": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "″": '"',
    # Em dash joins clauses ("it—fresh"), so give it spaces; en dash is
    # usually a range ("10–12") and stays tight.
    "—": " - ", "–": "-", "‒": "-", "−": "-",
    "…": "...",
    "•": "-", "·": "-",
    " ": " ", " ": " ", " ": " ",
    "×": "x",
}
_CHAR_TABLE = str.maketrans(_CHAR_MAP)


def sanitize_sms(text: str) -> str:
    """Plain-ASCII, markdown-free version of `text`."""
    if not text:
        return text
    t = text.translate(_CHAR_TABLE)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)          # **bold**
    t = re.sub(r"__(.+?)__", r"\1", t)              # __bold__
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", t)     # # headers
    # Accented letters -> base letter (cafe), anything else non-ASCII dropped.
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii")
    t = re.sub(r"[ \t]{2,}", " ", t)                # doubled spaces (e.g. "it — fresh")
    t = re.sub(r"[ \t]+\n", "\n", t)                # trailing spaces
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


# Field labels the order read-back restates ("Name: ...", "Guests: ...").
_RECAP_LABELS = (
    r"name",
    r"(?:event\s*)?(?:date|time|date\s*/\s*time|date\s+and\s+time)|event",
    r"guests?|guest\s*count|headcount",
    r"deliver(?:y)?(?:\s*address)?|pickup|pick-up|address|location",
    r"items?|menu(?:\s*items)?|order|selected\s*items",
)


def is_order_recap(text: str) -> bool:
    """True if `text` is the LEAD CAPTURE confirmation that restates the order.

    Heuristic: at least 3 of the recap field labels appear as "Label:" at the
    start of a line (optionally bulleted). Menu or category lists don't use
    these labels, so they still get shortened.
    """
    hits = 0
    for label in _RECAP_LABELS:
        if re.search(rf"(?im)^\s*[-*]?\s*(?:{label})\s*:", text or ""):
            hits += 1
    return hits >= 3


def needs_shortening(text: str) -> bool:
    return bool(text) and len(text) > SMS_SOFT_LIMIT and not is_order_recap(text)


_SHORTEN_PROMPT = f"""You shorten text messages written by a catering assistant to a customer.

Rewrite the message to under {SMS_SOFT_LIMIT - 20} characters. Rules:
- Keep it warm and natural, in the same voice.
- Keep every price, number, date, item name, and phone number that matters to the reply. Do not add any new facts.
- End with at most ONE question. If the message asks several, keep only the most important next question.
- If it lists many options, keep the list to short item names on one line, or name the categories and ask which one to detail.
- Plain ASCII only, no markdown, no numbered lists.
Return ONLY the rewritten message."""


def shorten_reply(client, model: str, text: str) -> str:
    """Rewrite an over-long reply. Returns the sanitized original on any failure
    or if the rewrite isn't actually shorter."""
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": _SHORTEN_PROMPT},
                {"role": "user", "content": text},
            ],
        )
        short = sanitize_sms(resp.choices[0].message.content or "")
    except Exception:
        logger.exception("Reply shortening failed; sending original reply")
        return text
    if not short or len(short) >= len(text):
        return text
    logger.info("Shortened SMS reply from %d to %d chars", len(text), len(short))
    return short
