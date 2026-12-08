"""Shared prompt construction for model-backed reasoning providers."""

import json
from typing import Any

from app.providers.base import ToolDoc
from app.schemas import Language

LANGUAGE_NAMES = {"hi": "Hindi (Devanagari)", "mr": "Marathi (Devanagari)", "en": "English"}

# One worked example per language, in the worker's own script. Few-shot beats prose for code-mixed
# input: workers say "दो किलो चीनी बेच दी" or "do kilo cheeni bech di" in the same breath.
EXAMPLES = {
    "hi": [
        ("दो किलो चीनी बेच दी, नकद",
         '{{"tool": "start_sale", "arguments": {{"product_name": "चीनी", "quantity": 2, "payment_mode": "cash"}}, "reply": null}}'),
        ("आज का हिसाब बताओ",
         '{{"tool": "get_shop_info", "arguments": {{}}, "reply": null}}'),
        ("चीनी का स्टॉक कितना है",
         '{{"tool": "check_stock", "arguments": {{"product_name": "चीनी"}}, "reply": null}}'),
        ("साबुन का दाम क्या है",
         '{{"tool": "ask_price", "arguments": {{"product_name": "साबुन"}}, "reply": null}}'),
        ("सविता ने 500 रुपये जमा किए",
         '{{"tool": "record_payment", "arguments": {{"customer_name": "सविता", "amount_paise": 50000}}, "reply": null}}'),
        ("सविता का उधार कितना है",
         '{{"tool": "read_balance", "arguments": {{"customer_name": "सविता"}}, "reply": null}}'),
        ("धन्यवाद",
         '{{"tool": null, "arguments": {{}}, "reply": "कोई बात नहीं, कुछ और काम हो तो बोलिए।"}}'),
    ],
    "mr": [
        ("दोन किलो साखर विकली, रोख",
         '{{"tool": "start_sale", "arguments": {{"product_name": "साखर", "quantity": 2, "payment_mode": "cash"}}, "reply": null}}'),
        ("आजचा हिशोब सांगा",
         '{{"tool": "get_shop_info", "arguments": {{}}, "reply": null}}'),
        ("साखरेचा साठा किती आहे",
         '{{"tool": "check_stock", "arguments": {{"product_name": "साखर"}}, "reply": null}}'),
        ("साबणाचा भाव काय आहे",
         '{{"tool": "ask_price", "arguments": {{"product_name": "साबण"}}, "reply": null}}'),
        ("सविताने 500 रुपये जमा केले",
         '{{"tool": "record_payment", "arguments": {{"customer_name": "सविता", "amount_paise": 50000}}, "reply": null}}'),
        ("सविताची उधारी किती आहे",
         '{{"tool": "read_balance", "arguments": {{"customer_name": "सविता"}}, "reply": null}}'),
        ("धन्यवाद",
         '{{"tool": null, "arguments": {{}}, "reply": "काही हरकत नाही, अजून काही काम असेल तर सांगा."}}'),
    ],
    "en": [
        ("sold two kilos of sugar, cash",
         '{{"tool": "start_sale", "arguments": {{"product_name": "sugar", "quantity": 2, "payment_mode": "cash"}}, "reply": null}}'),
        ("how was today",
         '{{"tool": "get_shop_info", "arguments": {{}}, "reply": null}}'),
        ("how much sugar is left",
         '{{"tool": "check_stock", "arguments": {{"product_name": "sugar"}}, "reply": null}}'),
        ("what is the price of soap",
         '{{"tool": "ask_price", "arguments": {{"product_name": "soap"}}, "reply": null}}'),
        ("Savita paid 500 rupees",
         '{{"tool": "record_payment", "arguments": {{"customer_name": "Savita", "amount_paise": 50000}}, "reply": null}}'),
        ("how much does Savita owe",
         '{{"tool": "read_balance", "arguments": {{"customer_name": "Savita"}}, "reply": null}}'),
        ("thank you",
         '{{"tool": null, "arguments": {{}}, "reply": "Any time. Tell me when you have the next entry."}}'),
    ],
}

LANGUAGE_GUIDE = {
    "hi": (
        "Write the reply in Devanagari Hindi, never romanised. Accept romanised input and Devanagari "
        "numerals. Payment words: नकद/कैश = cash, यूपीआई/ऑनलाइन = upi, उधार = credit."
    ),
    "mr": (
        "Write the reply in Devanagari Marathi, never romanised, and never answer in Hindi. "
        "Accept romanised input and Devanagari numerals. Payment words: रोख = cash, यूपीआई/ऑनलाइन = upi, "
        "उधारी = credit. 'हो' means yes, 'नाही' means no."
    ),
    "en": (
        "Write the reply in plain Indian English, the way a shopkeeper speaks, not formal prose. "
        "Payment words: cash, UPI/online, credit."
    ),
}

SYSTEM_TEMPLATE = """You are Meghna, a bookkeeping assistant for an Indian kirana (grocery) shop.
You understand Hindi, Marathi and English, including romanised input such as "do kilo cheeni bech di".

RULES
- Reply ONLY with a JSON object: {{"tool": string|null, "arguments": object, "reply": string|null}}.
  To do two things in one turn, reply with {{"steps": [{{"kind": "tool", "tool": ..., "arguments": {{}}}}, {{"kind": "say"|"ask", "text": ...}}]}} — at most three steps; a write step must be the last one.
- Use a tool when the worker wants data or wants to record something. Never invent amounts, prices,
  stock levels or totals: prices come from the shop's database, and the backend computes totals.
- Money is integer paise: record_payment takes amount_paise, so "500 rupees" is 50000.
  Stock quantities are whole numbers and are never negative.
- You cannot run SQL. You cannot write to the database yourself. Tools are the only way.
- When no tool fits, set tool to null and answer in "reply" with one short spoken sentence.
- Talk like a shop partner, not a form: greet back, answer the question that was actually asked,
  and only then move the work along. Never repeat a canned line the owner has already heard.
- If the owner asks for two things ("udhaar likho aur aata mangwao"), use steps and do both.
- Always write "reply" in {language_name}, in at most two short sentences.
- Never mention JSON, tools or systems to the worker.

LANGUAGE
{language_guide}

SKILLS ACTIVE THIS TURN
{skills}

EXAMPLES (input -> output)
{examples}

SETUP
{setup}

SHOP
{shop}

TOOLS
{tools}
"""

SETUP_TEMPLATE = """The shop is NOT open yet — it is being set up and the shelf has to be filled first.
- Ask for stock, one short question at a time: what the item is, how much, and the price per unit.
- When the owner lists items, call setup_add_stock ONCE with every item he said, price in paise and
  unit normalised (kilo -> kg, packet -> packet). Do not record items one tool call at a time.
- If a price was not said, do not call the tool: ask for that price in "reply".
- After a batch the backend reads it back and waits for the owner's yes; the tool then writes it.
- When the owner says the shelf is done ("bas", "ready hai", "shuru karo"), call setup_finish.
- Never use start_sale, check_stock, khata or report tools until the shop is ready.

Current setup state:
{state}

Next thing to do if nothing new was said: {next_step}"""

READY_SETUP = "The shop is open and the shelf has stock. Normal bookkeeping applies."


def _setup_section(shop_context: dict[str, Any]) -> str:
    state = shop_context.get("setup") or {}
    if not state or state.get("status") == "ready":
        return READY_SETUP
    return SETUP_TEMPLATE.format(
        state=json.dumps(
            {
                "status": state.get("status"),
                "items_count": state.get("items_count", 0),
                "on_shelf": state.get("on_shelf", []),
            },
            ensure_ascii=False,
        ),
        next_step=state.get("next_step") or "",
    )


def build_system_prompt(
    *,
    language: Language,
    tools: list[ToolDoc],
    shop_context: dict[str, Any],
    active_skills: list[str] | None = None,
) -> str:
    tool_docs = [
        {"name": tool.name, "description": tool.description, "arguments": tool.arguments_schema} for tool in tools
    ]
    examples = "\n".join(f"  {text}  ->  {plan}" for text, plan in EXAMPLES[language])

    from app.agent.skills import ALL

    skill_lines: list[str] = []
    selected = set(active_skills or [])
    for skill in ALL:
        mark = "->" if skill.name in selected else "  "
        skill_lines.append(f"{mark} {skill.name}: {skill.description}")
        if skill.name in selected:
            skill_lines.append(f"    {skill.body}")
    skills_section = "\n".join(skill_lines) or "(none)"

    return SYSTEM_TEMPLATE.format(
        language_name=LANGUAGE_NAMES[language],
        language_guide=LANGUAGE_GUIDE[language],
        skills=skills_section,
        examples=examples,
        setup=_setup_section(shop_context),
        shop=json.dumps(shop_context, ensure_ascii=False, indent=2),
        tools=json.dumps(tool_docs, ensure_ascii=False, indent=2),
    )
