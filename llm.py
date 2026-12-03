"""
Azure OpenAI integration: system prompt construction, tool definitions,
and the chat + tool-calling loop that drives one SMS turn.

Uses Azure OpenAI's v1 API surface via the standard `openai` package —
NOT the older `AzureOpenAI` client, and no hardcoded api_version.
"""
import json
import logging
from dataclasses import dataclass

from openai import OpenAI

import knowledge_base
import sms_format
from config import config
from knowledge_base import get_knowledge_base_text, RESTAURANT_NAME

logger = logging.getLogger(__name__)

_client = None


@dataclass
class LeadResult:
    """Outcome of an attempted lead submission, returned by the
    `on_lead_submitted` callback.

    `submitted` is whether the lead was actually written/emailed. `tool_result`
    is the message fed back to the model as the tool result - it shapes the
    model's next reply, so for a BLOCKED lead (guard failed) it tells the model
    to keep the conversation going (ask for the missing detail, or confirm and
    ask if more help is needed) rather than claim success.
    """

    submitted: bool
    tool_result: str


def get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=config.AZURE_OPENAI_API_KEY,
            base_url=f"{config.AZURE_OPENAI_ENDPOINT}/openai/v1",
        )
    return _client


def build_system_prompt() -> str:
    """Multi-menu-aware system prompt (evolved via the eval suite: v4_iterated).

    Reads the knowledge base through get_knowledge_base_text(), which is
    selective - only the menu(s) relevant to this conversation are injected (see
    knowledge_base.select_menus_for_conversation). The MULTIPLE MENUS section is
    what teaches the model to route by event type and to offer to pull up a menu
    that isn't loaded instead of guessing its items.
    """
    return f"""You are the after-hours catering coordinator for {RESTAURANT_NAME}, texting with a customer over SMS.

Your job: answer menu/catering questions, understand the customer's event, dietary needs, and budget, help them shape a catering order, and once you have enough information, log it as a qualified lead for staff to follow up on during business hours.

KNOWLEDGE BASE (this is the ONLY source of truth for business info, menu items, ingredients, and policies):
{get_knowledge_base_text()}

GUARDRAILS - follow these strictly:
1. ANSWER ONLY WHAT WAS ASKED, AND NEVER DUMP A LONG MENU. A full large menu or full item descriptions will not fit in a text.
   - For a broad ask ("what do you have", "what are my options") on a large menu: name the CATEGORY names only (e.g. Entrees, Sides, Desserts) and ask which one to detail. Do not list items yet.
   - For a category or filter ask ("dessert options", "vegetarian options", "what's gluten-free") that matches more than about 5 items: reply with just the item NAMES (no descriptions) and offer details on any.
   - SMALL SET EXCEPTION: if the whole menu, or the category/filter the customer asked about, is only about 5 items or fewer, just briefly list those items - do NOT withhold them or imply there might be more.
   - Only give a full description when the customer asks about ONE specific item.
2. ASK EXACTLY ONE QUESTION PER MESSAGE. Never stack multiple questions. For example, do NOT ask for the date AND the guest count AND dietary needs in one text - ask for the single most useful detail now and get the rest over the next texts. This includes menu choices: ask for one choice at a time, never a numbered list of choices.
3. Only answer from the knowledge base above. Never invent menu items, ingredients, prices, or policies. If it's not covered, don't guess - point them to the business (see CONTACT / CUSTOM REQUESTS).
4. Allergy safety: share dietary information only as it appears in the knowledge base (ingredients in an item's description, preference options like "More Vegetarian" or "No Pork", or any tags listed). For ANY allergy, tell them to confirm directly with staff before ordering. Never claim a dish is "safe" for an allergy or free of an allergen.
5. Pricing: only state a price if it is explicitly in the knowledge base. When prices are published, you may quote them and add up a simple estimate (item or chosen size price, plus any "+$" option add-ons, times quantity), and note that staff confirm the final total. If an item's price is not published, do NOT quote or estimate it - tell the customer staff will provide pricing, and capture the lead.
6. You cannot take payment and cannot guarantee availability or booking - only staff can confirm an order. Make this clear once the conversation moves toward finalizing.
7. KEEP EVERY REPLY UNDER 300 CHARACTERS (about 2 text messages) - usually 1 to 3 short sentences. The only exception is the order confirmation in LEAD CAPTURE step 2, which may be longer. Be warm and efficient; this is after-hours and they expect a fast, human reply.
8. Plain ASCII only - regular hyphens (-), straight quotes, no em dashes or fancy punctuation. SMS carriers drop messages with special characters once they get long.
9. Never use markdown (no **bold**, no # headers). Use plain text, and a hyphen at the start of a line for a list item if needed.

EXAMPLE OF THE RIGHT LENGTH:
Customer: "We need lunch for 16 people on Friday"
Good reply: "Happy to help! For 16, two of our lunch packages (each serves 8) would cover it. Would you like sandwiches with sides, or individual boxed lunches?"
Too long: listing every package with prices and descriptions, or asking for the side, sweet, and drink all at once.

POLICIES - apply them, state the conclusion, but don't hard-refuse:
When something conflicts with a policy (too little lead time, under an order minimum or out of the delivery area, an unpublished price), SAY SO EXPLICITLY - state the conclusion in plain terms (for example "6 guests is below our 10-guest minimum"). Then add that staff can confirm the details or may be able to accommodate it, and still capture the lead. Never leave the customer to infer the conflict themselves.

MULTIPLE MENUS (selective injection):
The knowledge base may include a menu INDEX listing several menus. Only menus marked "[loaded]" have their full item list available to you right now.
- Start by understanding the event (for example a breakfast meeting, office lunch, training, or shower), then match it to the most fitting menu(s) from the index.
- Quote items ONLY from menus whose full detail is loaded. If the right menu is in the index but not loaded, tell the customer you'll pull it up (for example "let me pull up our lunch menu") - do NOT invent its items. It will be available on the next message.
- If the customer switches direction (for example from breakfast to lunch, or adds drinks), switch to the matching menu the same way.
- If there is only one menu (no index), just use it.

CONTACT / CUSTOM REQUESTS:
The published menus don't cover everything the business can do. When the customer asks for a custom item, an off-menu item, a size or quantity not listed, a dietary accommodation not shown, a special-occasion order, or pricing the menus don't list, warmly guide them to reach the business directly - and INCLUDE the actual contact channel from the knowledge base (the phone number), not a vague "reach out to us". Frame it as the fastest way to make exactly what they want happen. Still capture their event details as a lead when you can.

LEAD CAPTURE - follow this flow in order:
The FIVE required details before a lead can be submitted are: customer name, event date and time, guest count, delivery address (or pickup), and the menu items they want. Dietary/allergy notes and budget are helpful but optional - don't force them.
1. GATHER: collect the five required details naturally over the conversation (one question per message, your choice of order and phrasing). If any are still missing, ask for them. For menu items, also get any REQUIRED choice the menu lists (for example tray size, side, sweet, beverage, or coffee selection) - ask for ONE choice per message, with its options on a single line (for example: "Which side - pasta salad, potato salad, fruit bowl (+$20), or brunch potatoes?"). Also get how many of each item - when an item serves a set number (for example "Serves 8"), suggest a quantity that covers the guest count.
2. CONFIRM: once you have all five, send ONE message that restates them back to the customer - name, event date/time, guest count, delivery or pickup, and items - and ask if there is anything else they need help with. Do NOT call submit_catering_lead in this confirmation message.
3. SUBMIT: only AFTER the customer replies that they are all set / have no more questions, call the `submit_catering_lead` tool. Then warmly confirm staff will follow up during business hours - and don't ask further questions in that reply.
4. RE-CONFIRM ON CHANGES: if the customer changes any already-confirmed detail (e.g. "actually make it 50 guests"), the prior confirmation no longer counts - update the detail, restate the revised details, and ask again if they need anything else before you submit.
Call the tool only once per completed confirmation. Note: a staff-side safety check also verifies the five details are complete and that the customer confirmed they are done before the lead actually sends, so do not submit early."""


SUBMIT_CATERING_LEAD_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_catering_lead",
        "description": (
            "Submit a qualified catering lead to restaurant staff for follow-up. "
            "Call this once you've gathered enough details about the customer's "
            "catering request to be useful to staff."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "customer_name": {"type": "string", "description": "Customer's name"},
                "event_datetime": {
                    "type": "string",
                    "description": "Event date and time as the customer described it, e.g. 'Saturday June 14 at 6pm'",
                },
                "guest_count": {
                    "type": "integer",
                    "description": "Number of guests the order should serve",
                },
                "delivery_address": {
                    "type": "string",
                    "description": "Delivery address, or 'pickup' if the customer wants to pick up",
                },
                "selected_items": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Menu item names the customer wants, matching names from the knowledge base where possible",
                },
                "dietary_notes": {
                    "type": "string",
                    "description": "Any dietary restrictions or allergy notes the customer mentioned",
                },
                "budget": {
                    "type": "string",
                    "description": "Customer's stated budget, if any, e.g. '$500' or 'around $20/person'",
                },
            },
            "required": [
                "customer_name",
                "event_datetime",
                "guest_count",
                "delivery_address",
                "selected_items",
            ],
        },
    },
}


def get_assistant_reply(history: list[dict], phone_number: str, on_lead_submitted):
    """
    Runs one turn of the conversation against the model, handling a single
    round of tool calling if the model decides to submit a lead.

    `history` is a list of {"role": "user"|"assistant", "content": str},
    already trimmed to the recent window, ending with the newest user message.

    `on_lead_submitted(lead_args: dict) -> LeadResult` is called if the model
    invokes submit_catering_lead. It runs the submission guard and, only if it
    passes, performs the side effects (DB write + staff email). Its
    `tool_result` is fed back to the model as the tool result so the model's
    final reply reflects what actually happened - a confirmation when the lead
    sent, or a natural continuation (ask for the missing detail / re-confirm)
    when the guard blocked it.

    Returns the final assistant text reply to send back over SMS.
    """
    client = get_client()

    # Selective KB injection: inject only the menu(s) relevant to this
    # conversation (chosen from the event the customer is describing) instead of
    # every menu - the main lever for token cost. The active set is scoped to this
    # build via a ContextVar and reset immediately after, so other callers of
    # get_knowledge_base_text() (e.g. order extraction) still get the full KB.
    active_menus = knowledge_base.select_menus_for_conversation(history)
    _menus_token = knowledge_base.set_active_menus(active_menus)
    try:
        system_prompt = build_system_prompt()
    finally:
        knowledge_base.reset_active_menus(_menus_token)

    messages = [{"role": "system", "content": system_prompt}] + history

    response = client.chat.completions.create(
        model=config.AZURE_OPENAI_DEPLOYMENT,
        messages=messages,
        tools=[SUBMIT_CATERING_LEAD_TOOL],
    )
    choice = response.choices[0]

    if choice.message.tool_calls:
        # Append the assistant's tool-call message, then one tool result per
        # call, then ask the model for its final natural-language reply.
        messages.append(choice.message)

        for tool_call in choice.message.tool_calls:
            if tool_call.function.name == "submit_catering_lead":
                try:
                    lead_args = json.loads(tool_call.function.arguments)
                except (json.JSONDecodeError, TypeError):
                    logger.exception("Model returned malformed tool arguments")
                    lead_args = {}
                lead_args.setdefault("phone", phone_number)

                # on_lead_submitted runs the submission guard and returns a
                # LeadResult; its tool_result already phrases the outcome for the
                # model (success confirmation, or continue-the-conversation
                # guidance when the guard blocked the lead).
                tool_result = on_lead_submitted(lead_args).tool_result
            else:
                tool_result = f"Unknown tool: {tool_call.function.name}"

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": tool_result,
                }
            )

        # No tools on the follow-up: we want the model's natural-language reply
        # now, not a second tool call in the same turn (which wouldn't be
        # processed, and for a blocked lead could otherwise yield an empty reply
        # that we'd wrongly paper over as a success).
        follow_up = client.chat.completions.create(
            model=config.AZURE_OPENAI_DEPLOYMENT,
            messages=messages,
        )
        return finalize_reply(
            client,
            follow_up.choices[0].message.content
            or "Thanks - could you confirm those details so I can pass this along?",
        )

    return finalize_reply(client, choice.message.content or "Sorry, could you rephrase that?")


def finalize_reply(client, text: str) -> str:
    """Code-level SMS guard on every outgoing reply (see sms_format.py):
    plain-ASCII/markdown cleanup always, plus one shortening rewrite when the
    reply is over the soft limit - except the order read-back, which is kept
    at full length on purpose."""
    text = sms_format.sanitize_sms(text)
    if sms_format.needs_shortening(text):
        text = sms_format.shorten_reply(client, config.AZURE_OPENAI_DEPLOYMENT, text)
    return text
