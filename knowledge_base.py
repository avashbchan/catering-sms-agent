"""
EA Bake knowledge base - MULTI-MENU, SELECTIVE-INJECTION READY.

*** THIS (plus the markdown in kb_data/) IS WHAT A NON-DEVELOPER EDITS TO
    UPDATE THE MENUS. ***

The business has several catering menus (breakfast, lunch, individual boxes,
brunch bites, bakery & pantry, holiday preorders, beverages, add-ons), with
published prices. The always-true business info (ordering and pricing rules,
contact, allergy guidance, custom/off-menu redirect) lives in
kb_data/business.md; each menu's items live in kb_data/menus/<key>.md.
To edit a menu, edit that markdown file. To add a menu, drop a new
kb_data/menus/<key>.md and add an entry to MENUS below.

Two rendering modes:
  - Multi-menu (production default): `get_knowledge_base_text()` returns the
    business info + a menu index + the full detail of the requested menus.
    `render_kb(active_menus)` lets you inject only the relevant menu(s) to cut
    token cost (see "Selective injection" note at the bottom).
  - Legacy simple-menu: if a flat `MENU` list is set (this is how the eval
    fixtures inject small synthetic menus with allergen tags), the renderer
    falls back to the old single-menu format. Production leaves MENU empty.
"""
import contextvars
import os
from functools import lru_cache

from business_info import BUSINESS

# Business identity. Sourced from business_info.py (the typed mirror of the
# business.md contact block) so the name lives in exactly one place in code.
# To rebrand, edit business_info.py (and the business.md contact block).
RESTAURANT_NAME = BUSINESS.name

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_KB_DATA = os.path.join(_THIS_DIR, "kb_data")
_MENUS_DIR = os.path.join(_KB_DATA, "menus")
_BUSINESS_PATH = os.path.join(_KB_DATA, "business.md")


# ======================================================================
# Multi-menu knowledge base
# ======================================================================

# The always-injected menu INDEX. key -> metadata. `key` must match
# kb_data/menus/<key>.md. `event_types` help a router (or the model) match a
# customer's event to a menu; `blurb` is the one-liner shown in the index so the
# model knows a menu exists even when its detail isn't loaded.
MENUS = {
    "breakfast": {
        "name": "Breakfast",
        "event_types": ["breakfast", "brunch", "morning meeting", "breakfast meeting", "early meeting"],
        "blurb": "Breakfast and brunch packages (serve 8), breakfast sandwich and burrito trays, quiche, oatmeal, bagels, smoked salmon board, pastry trays, fruit, yogurt parfaits.",
    },
    "lunch": {
        "name": "Lunch",
        "event_types": ["lunch", "office lunch", "team lunch", "meeting", "luncheon"],
        "blurb": "Lunch packages (serve 8) with sandwiches, sides, sweets and beverages; sandwich and wrap trays; salads and sides.",
    },
    "boxes": {
        "name": "Individual Boxes",
        "event_types": ["training", "boxed lunch", "individual", "large group", "grab-and-go"],
        "blurb": "Individually packed breakfast boxes, sandwich boxes, and lunch bags, priced per box.",
    },
    "brunch_bites": {
        "name": "Brunch Bites",
        "event_types": ["shower", "baby shower", "bridal shower", "light gathering", "party"],
        "blurb": "Shareable mini croissant sandwiches, petite quiche, mini dessert and dessert bar trays.",
    },
    "bakery": {
        "name": "Bakery Preorders & Pantry",
        "event_types": ["bakery", "pastries by the dozen", "dessert", "gift", "take-home"],
        "blurb": "Pastries and croissants by the dozen, Danish coffee cake, seasonal sugar cookies, cookie boxes, mimosa kit, jam, granola, brunch board.",
    },
    "holiday": {
        "name": "Holiday Preorders",
        "event_types": ["holiday", "christmas", "thanksgiving", "holiday party", "gift"],
        "blurb": "Seasonal holiday cookies, walnut roll, stollen, challah, and pies (availability depends on date).",
    },
    "beverages": {
        "name": "Beverage Service",
        "event_types": ["coffee", "drinks", "beverages"],
        "blurb": "Joe in a Box coffee, hot tea service, gallons of orange juice, lemonade and iced tea, bottled water.",
    },
    "add_ons": {
        "name": "Catering Add Ons",
        "event_types": ["extras", "add-ons", "plates and utensils"],
        "blurb": "Extra sides, cookies, chips, fruit cups, additional sandwiches, plates, utensils, and trays.",
    },
}


def menu_keys():
    return list(MENUS)


@lru_cache(maxsize=None)
def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def _normalize_active(active_menus) -> list:
    """Coerce a caller-provided active set into validated, de-duplicated known
    menu keys (order preserved)."""
    if not active_menus:
        return []
    if isinstance(active_menus, str):
        active_menus = [active_menus]
    seen = []
    for key in active_menus:
        k = str(key).strip()
        if k in MENUS and k not in seen:
            seen.append(k)
    return seen


def _menu_index(active: list) -> str:
    lines = [
        "=== AVAILABLE MENUS ===",
        "This business has several catering menus. Only the menu(s) marked "
        "[loaded] below have their full item list available right now. For any "
        "other menu, tell the customer you can pull it up - do NOT guess its "
        "items.",
    ]
    for key, meta in MENUS.items():
        state = "loaded" if key in active else "not loaded"
        events = ", ".join(meta["event_types"][:4])
        lines.append(f"- {meta['name']} [{state}] - {meta['blurb']} (good for: {events})")
    return "\n".join(lines)


def render_kb(active_menus=None) -> str:
    """Render the injected KB text for a given active menu set.

    active_menus: a menu key, a list of keys, or None. Unknown keys are ignored.
    With no active menus, only business info + the menu index are injected
    (routing mode) - useful once a menu router is wired up. `get_knowledge_base_text`
    below defaults to loading ALL menus so the agent works without a router.
    """
    active = _normalize_active(active_menus)
    parts = [_read(_BUSINESS_PATH), "", _menu_index(active)]
    if active:
        parts.append("")
        parts.append("=== LOADED MENU DETAIL ===")
        for key in active:
            parts.append("")
            parts.append(f"## {MENUS[key]['name'].upper()} MENU")
            parts.append(_read(os.path.join(_MENUS_DIR, f"{key}.md")))
    else:
        parts.append("")
        parts.append(
            "No specific menu is loaded yet. Ask what kind of event the customer "
            "is planning, match it to one of the menus above, and load that menu."
        )
    return "\n".join(parts)


# ======================================================================
# Selective injection: pick which menu(s) to inject from the conversation
#
# This is the production port of what the eval suite did with an explicit
# `active_menus` per test: choose the relevant menu(s) from the customer's
# event so only those are injected, instead of paying for every menu every message.
# ======================================================================

# The active menu set for the current conversation turn. A ContextVar (not a
# plain global) so concurrent requests/threads don't clobber each other.
# Value None => inject ALL menus (the safe default, e.g. for order extraction);
# a list => inject exactly those; [] => index only (routing mode).
_active_menus_var = contextvars.ContextVar("active_menus", default=None)


def set_active_menus(keys):
    """Set the active menu set for the current context. Returns a token to pass
    to reset_active_menus() in a finally block."""
    return _active_menus_var.set(keys)


def reset_active_menus(token):
    _active_menus_var.reset(token)


# Trigger substrings per menu: the manifest event_types plus a few obvious menu
# names/synonyms. Matched case-insensitively against the conversation text.
def _triggers(key, meta):
    extra = {
        "breakfast": ["breakfast", "brunch", "morning", "bagel", "quiche", "burrito", "oatmeal",
                      "parfait", "yogurt", "pastry", "pastries", "coffee cake", "smoked salmon", "fruit"],
        "lunch": ["lunch", "sandwich", "wrap", "salad", "office", "meeting", "corporate", "work"],
        "boxes": ["box", "boxed", "individual", "individually", "training", "lunch bag", "grab and go",
                  "grab-and-go", "per person"],
        "brunch_bites": ["shower", "bites", "mini", "petite", "appetizer", "finger food", "dessert tray",
                         "party"],
        "bakery": ["bakery", "dozen", "cookie", "danish", "cinnamon roll", "croissant", "almond",
                   "macaroon", "florentine", "mimosa", "jam", "granola", "dessert", "sweets", "gift"],
        "holiday": ["holiday", "christmas", "xmas", "thanksgiving", "hanukkah", "new year", "pie",
                    "stollen", "challah", "snowman", "walnut roll"],
        "beverages": ["coffee", "tea", "juice", "lemonade", "water", "drink", "beverage", "joe in a box"],
        "add_ons": ["add on", "add-on", "extra", "plates", "utensils", "napkins", "chips", "forks"],
    }.get(key, [])
    return [t.lower() for t in (list(meta["event_types"]) + [meta["name"].lower()] + extra)]


def select_menus_for_conversation(messages, max_menus=4):
    """Return the menu keys relevant to a conversation, newest mention first.

    `messages` is the {"role","content"} history (any subset). Scans newest to
    oldest so a customer who switches direction (breakfast -> lunch) gets the new
    menu(s) first. Returns [] when nothing matches, so the agent stays in
    routing mode (business + index only) and asks what kind of event it is.
    Capped at `max_menus` to bound token cost.
    """
    selected = []
    for msg in reversed(list(messages or [])):
        text = str((msg or {}).get("content", "")).lower()
        if not text:
            continue
        for key, meta in MENUS.items():
            if key in selected:
                continue
            if any(trigger in text for trigger in _triggers(key, meta)):
                selected.append(key)
                if len(selected) >= max_menus:
                    return selected
    return selected


# ======================================================================
# Legacy simple-menu interface (kept for backward compatibility)
#
# Production leaves MENU empty, so get_knowledge_base_text() uses the multi-menu
# renderer above. The eval suite's synthetic fixtures (small allergen-tagged
# test menus) patch MENU/CATERING_POLICY/... at runtime; when MENU is non-empty
# the renderer falls back to this single-menu format, and estimate_order_value /
# find_menu_item operate on it.
# ======================================================================

ALLERGEN_TAGS = ["nuts", "peanuts", "dairy", "gluten", "shellfish", "soy", "egg"]
DIETARY_TAGS = ["vegetarian", "vegan", "gluten-free"]
MENU = []          # empty in production -> multi-menu mode
CATERING_POLICY = {}   # populated only in legacy/eval mode


def _format_menu_for_prompt() -> str:
    lines = []
    by_category = {}
    for item in MENU:
        by_category.setdefault(item["category"], []).append(item)
    for category, items in by_category.items():
        lines.append(f"\n{category}:")
        for item in items:
            allergen_str = ", ".join(item["allergens"]) if item["allergens"] else "none listed"
            dietary_str = ", ".join(item["dietary"]) if item["dietary"] else "none"
            lines.append(
                f"  - {item['name']} - ${item['price_per_person']}/person. "
                f"{item['description']} "
                f"[Allergens: {allergen_str}] [Dietary: {dietary_str}]"
            )
    return "\n".join(lines)


def _format_policy_for_prompt() -> str:
    p = CATERING_POLICY
    return (
        f"  - Order minimum: {p['order_minimum_guests']} guests or ${p['order_minimum_dollars']}, whichever is greater.\n"
        f"  - Lead time: at least {p['lead_time_hours']} hours' notice is required.\n"
        f"  - {p['service_area_note']}\n"
        f"  - {p['delivery_fee']}\n"
        f"  - {p['deposit_note']}\n"
        f"  - {p['kitchen_note']}"
    )


def _render_legacy() -> str:
    return (
        f"=== {RESTAURANT_NAME} - CATERING MENU ===\n"
        f"{_format_menu_for_prompt()}\n\n"
        f"=== CATERING POLICIES ===\n"
        f"{_format_policy_for_prompt()}\n\n"
        f"=== TRACKED ALLERGEN TAGS ===\n{', '.join(ALLERGEN_TAGS)}\n"
        f"=== TRACKED DIETARY TAGS ===\n{', '.join(DIETARY_TAGS)}"
    )


def get_knowledge_base_text() -> str:
    """Render the KB as plain text for injection into the system prompt.

    - Legacy simple-menu mode (a flat MENU is set): the old single-menu format.
    - Multi-menu mode (production default, MENU empty): business info + index +
      the menu detail for the ACTIVE set (see set_active_menus /
      select_menus_for_conversation). When no active set is in context (e.g. a
      direct call for order extraction), all menus are injected so nothing is
      missing.
    """
    if MENU:
        return _render_legacy()
    active = _active_menus_var.get()
    keys = menu_keys() if active is None else active
    return render_kb(keys)


def find_menu_item(name: str):
    """Case-insensitive lookup of a menu item by (partial) name (legacy MENU)."""
    name_lower = name.lower().strip()
    for item in MENU:
        if item["name"].lower() == name_lower:
            return item
    for item in MENU:
        if name_lower in item["name"].lower() or item["name"].lower() in name_lower:
            return item
    return None


def estimate_order_value(selected_items, guest_count):
    """
    Best-effort estimate of order value from KB prices (legacy MENU).
    Returns (estimated_total, matched_items, unmatched_items).

    Only used by the email fallback when order extraction fails. Production
    menus live in markdown (MENU is empty), so this returns 0 with everything
    unmatched there - the OrderSummary extraction is what prices EA Bake's
    published menu. It stays functional for the priced eval fixtures.
    """
    if not guest_count or guest_count <= 0:
        guest_count = 1
    matched_items, unmatched_items = [], []
    per_person_total = 0.0
    for raw_name in selected_items or []:
        item = find_menu_item(raw_name)
        if item:
            matched_items.append(item)
            per_person_total += item["price_per_person"]
        else:
            unmatched_items.append(raw_name)
    estimated_total = round(per_person_total * guest_count, 2)
    return estimated_total, matched_items, unmatched_items


# ----------------------------------------------------------------------
# Selective injection (token savings) - how to enable it later
#
# llm.get_assistant_reply already does this: it picks the active set with
# select_menus_for_conversation() (keyword triggers above) and builds the
# system prompt with only those menus loaded. Calls with no active set (e.g.
# order extraction) get every menu so pricing lookups never miss an item.
# ----------------------------------------------------------------------
