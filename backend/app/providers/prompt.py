"""Shared prompt construction for model-backed reasoning providers.

The prompt is two blocks. The static block — who Meghna is, the rules, the language guide — is the
same bytes on every turn of a language, so it comes first and a provider can cache it. Everything
that moves (skills, examples, setup state, shop facts, tools) comes after it.
"""

import json
from typing import Any

from app.providers.base import ToolDoc
from app.schemas import Language

LANGUAGE_NAMES = {"hi": "Hindi (Devanagari)", "mr": "Marathi (Devanagari)", "en": "English"}

# Two worked examples per skill, in the worker's own script. Few-shot beats prose for code-mixed
# input: workers say "दो किलो चीनी बेच दी" or "do kilo cheeni bech di" in the same breath. Only the
# active skills' examples go into the prompt, so a turn carries the two or four it can use.
# The plans carry doubled braces; `examples_for` collapses them, so a stray brace cannot break the
# turn template.
SKILL_EXAMPLES: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    "setup": {
        "hi": (
            ("दुकान का नाम श्री गणेश किराना रखो",
             '{{"tool": "create_shop", "arguments": {{"name": "श्री गणेश किराना"}}, "reply": null}}'),
            ("चीनी 20 किलो 44 रुपये किलो, साबुन 10 पैकेट 30 रुपये",
             '{{"tool": "setup_add_stock", "arguments": {{"items": [{{"name": "चीनी", "quantity": 20, "unit": "kg", "price_paise": 4400}}, {{"name": "साबुन", "quantity": 10, "unit": "packet", "price_paise": 3000}}]}}, "reply": null}}'),
        ),
        "mr": (
            ("दुकानाचं नाव श्री गणेश किराना ठेवा",
             '{{"tool": "create_shop", "arguments": {{"name": "श्री गणेश किराना"}}, "reply": null}}'),
            ("साखर 20 किलो 44 रुपये किलो, साबण 10 पॅकेट 30 रुपये",
             '{{"tool": "setup_add_stock", "arguments": {{"items": [{{"name": "साखर", "quantity": 20, "unit": "kg", "price_paise": 4400}}, {{"name": "साबण", "quantity": 10, "unit": "packet", "price_paise": 3000}}]}}, "reply": null}}'),
        ),
        "en": (
            ("name the shop Shree Ganesh Kirana",
             '{{"tool": "create_shop", "arguments": {{"name": "Shree Ganesh Kirana"}}, "reply": null}}'),
            ("sugar 20 kilos at 44 rupees a kilo, soap 10 packets at 30",
             '{{"tool": "setup_add_stock", "arguments": {{"items": [{{"name": "sugar", "quantity": 20, "unit": "kg", "price_paise": 4400}}, {{"name": "soap", "quantity": 10, "unit": "packet", "price_paise": 3000}}]}}, "reply": null}}'),
        ),
    },
    "catalogue": {
        "hi": (
            ("साबुन का दाम क्या है",
             '{{"tool": "ask_price", "arguments": {{"product_name": "साबुन"}}, "reply": null}}'),
            ("साबुन का दाम 35 रुपये कर दो",
             '{{"tool": "set_price", "arguments": {{"product_name": "साबुन", "price_paise": 3500}}, "reply": null}}'),
        ),
        "mr": (
            ("साबणाचा भाव काय आहे",
             '{{"tool": "ask_price", "arguments": {{"product_name": "साबण"}}, "reply": null}}'),
            ("साबणाचा भाव 35 रुपये करा",
             '{{"tool": "set_price", "arguments": {{"product_name": "साबण", "price_paise": 3500}}, "reply": null}}'),
        ),
        "en": (
            ("what is the price of soap",
             '{{"tool": "ask_price", "arguments": {{"product_name": "soap"}}, "reply": null}}'),
            ("make soap 35 rupees",
             '{{"tool": "set_price", "arguments": {{"product_name": "soap", "price_paise": 3500}}, "reply": null}}'),
        ),
    },
    "stock": {
        "hi": (
            ("चीनी का स्टॉक कितना है",
             '{{"tool": "check_stock", "arguments": {{"product_name": "चीनी"}}, "reply": null}}'),
            ("चीनी का 20 किलो माल आया",
             '{{"tool": "receive_delivery", "arguments": {{"product_name": "चीनी", "quantity": 20}}, "reply": null}}'),
        ),
        "mr": (
            ("साखरेचा साठा किती आहे",
             '{{"tool": "check_stock", "arguments": {{"product_name": "साखर"}}, "reply": null}}'),
            ("साखरेचा 20 किलो माल आला",
             '{{"tool": "receive_delivery", "arguments": {{"product_name": "साखर", "quantity": 20}}, "reply": null}}'),
        ),
        "en": (
            ("how much sugar is left",
             '{{"tool": "check_stock", "arguments": {{"product_name": "sugar"}}, "reply": null}}'),
            ("20 kilos of sugar came in",
             '{{"tool": "receive_delivery", "arguments": {{"product_name": "sugar", "quantity": 20}}, "reply": null}}'),
        ),
    },
    "sale": {
        "hi": (
            ("दो किलो चीनी और एक साबुन बिल में डालो",
             '{{"tool": "start_sale", "arguments": {{"items": [{{"product_name": "चीनी", "quantity": 2}}, {{"product_name": "साबुन", "quantity": 1}}]}}, "reply": null}}'),
            ("नकद मिल गए",
             '{{"tool": "take_payment", "arguments": {{"payment_mode": "cash"}}, "reply": null}}'),
        ),
        "mr": (
            ("दोन किलो साखर आणि एक साबण बिलात टाका",
             '{{"tool": "start_sale", "arguments": {{"items": [{{"product_name": "साखर", "quantity": 2}}, {{"product_name": "साबण", "quantity": 1}}]}}, "reply": null}}'),
            ("रोख मिळाले",
             '{{"tool": "take_payment", "arguments": {{"payment_mode": "cash"}}, "reply": null}}'),
        ),
        "en": (
            ("two kilos of sugar and one soap in the bill",
             '{{"tool": "start_sale", "arguments": {{"items": [{{"product_name": "sugar", "quantity": 2}}, {{"product_name": "soap", "quantity": 1}}]}}, "reply": null}}'),
            ("cash received",
             '{{"tool": "take_payment", "arguments": {{"payment_mode": "cash"}}, "reply": null}}'),
        ),
    },
    "khata": {
        "hi": (
            ("सविता का 500 रुपये उधार लिखो",
             '{{"tool": "add_credit", "arguments": {{"customer_name": "सविता", "amount_paise": 50000}}, "reply": null}}'),
            ("सविता ने 500 रुपये जमा किए",
             '{{"tool": "record_payment", "arguments": {{"customer_name": "सविता", "amount_paise": 50000}}, "reply": null}}'),
        ),
        "mr": (
            ("सविताचं 500 रुपये उधारी लिहा",
             '{{"tool": "add_credit", "arguments": {{"customer_name": "सविता", "amount_paise": 50000}}, "reply": null}}'),
            ("सविताने 500 रुपये जमा केले",
             '{{"tool": "record_payment", "arguments": {{"customer_name": "सविता", "amount_paise": 50000}}, "reply": null}}'),
        ),
        "en": (
            ("Savita owes 500 rupees, write it down",
             '{{"tool": "add_credit", "arguments": {{"customer_name": "Savita", "amount_paise": 50000}}, "reply": null}}'),
            ("Savita paid 500 rupees",
             '{{"tool": "record_payment", "arguments": {{"customer_name": "Savita", "amount_paise": 50000}}, "reply": null}}'),
        ),
    },
    "supplier": {
        "hi": (
            ("राम ट्रेडर्स को कितना देना है",
             '{{"tool": "supplier_dues", "arguments": {{}}, "reply": null}}'),
            ("राम ट्रेडर्स को 2000 रुपये दे दिए",
             '{{"tool": "pay_supplier", "arguments": {{"supplier_name": "राम ट्रेडर्स", "amount_paise": 200000}}, "reply": null}}'),
        ),
        "mr": (
            ("राम ट्रेडर्सना किती द्यायचं आहे",
             '{{"tool": "supplier_dues", "arguments": {{}}, "reply": null}}'),
            ("राम ट्रेडर्सना 2000 रुपये दिले",
             '{{"tool": "pay_supplier", "arguments": {{"supplier_name": "राम ट्रेडर्स", "amount_paise": 200000}}, "reply": null}}'),
        ),
        "en": (
            ("how much do we owe Ram Traders",
             '{{"tool": "supplier_dues", "arguments": {{}}, "reply": null}}'),
            ("paid Ram Traders 2000 rupees",
             '{{"tool": "pay_supplier", "arguments": {{"supplier_name": "Ram Traders", "amount_paise": 200000}}, "reply": null}}'),
        ),
    },
    "order": {
        "hi": (
            ("चीनी का 20 किलो ऑर्डर बनाओ",
             '{{"tool": "draft_order", "arguments": {{"items": [{{"product_name": "चीनी", "quantity": 20}}]}}, "reply": null}}'),
            ("ऑर्डर भेज दो",
             '{{"tool": "send_order", "arguments": {{}}, "reply": null}}'),
        ),
        "mr": (
            ("साखरेचा 20 किलो ऑर्डर तयार करा",
             '{{"tool": "draft_order", "arguments": {{"items": [{{"product_name": "साखर", "quantity": 20}}]}}, "reply": null}}'),
            ("ऑर्डर पाठवा",
             '{{"tool": "send_order", "arguments": {{}}, "reply": null}}'),
        ),
        "en": (
            ("draft an order for 20 kilos of sugar",
             '{{"tool": "draft_order", "arguments": {{"items": [{{"product_name": "sugar", "quantity": 20}}]}}, "reply": null}}'),
            ("send the order",
             '{{"tool": "send_order", "arguments": {{}}, "reply": null}}'),
        ),
    },
    "inbox": {
        "hi": (
            ("बैक ऑफिस में क्या पड़ा है",
             '{{"tool": "open_inbox", "arguments": {{}}, "reply": null}}'),
            ("हाँ, यह वाला ठीक है",
             '{{"tool": "approve", "arguments": {{}}, "reply": null}}'),
        ),
        "mr": (
            ("बॅक ऑफिसमध्ये काय पडलं आहे",
             '{{"tool": "open_inbox", "arguments": {{}}, "reply": null}}'),
            ("हो, हे ठीक आहे",
             '{{"tool": "approve", "arguments": {{}}, "reply": null}}'),
        ),
        "en": (
            ("what is waiting in the back office",
             '{{"tool": "open_inbox", "arguments": {{}}, "reply": null}}'),
            ("yes, that one is fine",
             '{{"tool": "approve", "arguments": {{}}, "reply": null}}'),
        ),
    },
    "general": {
        "hi": (
            ("आज का हिसाब बताओ",
             '{{"tool": "get_shop_info", "arguments": {{}}, "reply": null}}'),
            ("सुबह की रिपोर्ट सुनाओ",
             '{{"tool": "morning_brief", "arguments": {{}}, "reply": null}}'),
        ),
        "mr": (
            ("आजचा हिशोब सांगा",
             '{{"tool": "get_shop_info", "arguments": {{}}, "reply": null}}'),
            ("सकाळची रिपोर्ट सांगा",
             '{{"tool": "morning_brief", "arguments": {{}}, "reply": null}}'),
        ),
        "en": (
            ("how was today",
             '{{"tool": "get_shop_info", "arguments": {{}}, "reply": null}}'),
            ("give me the morning brief",
             '{{"tool": "morning_brief", "arguments": {{}}, "reply": null}}'),
        ),
    },
}

# Every example in one list per language, for the tests that read the prompt's worked examples.
EXAMPLES: dict[str, list[tuple[str, str]]] = {
    language: [pair for skill in SKILL_EXAMPLES.values() for pair in skill[language]]
    for language in ("hi", "mr", "en")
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

# The cacheable prefix: identical bytes for every turn in a language. Nothing turn-specific may be
# added to this template — a changing byte here throws away the provider's prompt cache.
STATIC_TEMPLATE = """You are Meghna, a bookkeeping assistant for an Indian kirana (grocery) shop.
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
"""

TURN_TEMPLATE = """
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


def static_block(language: Language) -> str:
    """The cacheable prefix of the prompt for a language: the bytes no turn may change."""
    return STATIC_TEMPLATE.format(
        language_name=LANGUAGE_NAMES[language], language_guide=LANGUAGE_GUIDE[language]
    )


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


def examples_for(language: Language, active_skills: list[str] | None) -> list[tuple[str, str]]:
    """The worked examples of the skills this turn can use, at most two per skill."""
    names = [name for name in (active_skills or []) if name in SKILL_EXAMPLES]
    if not names:
        names = ["sale", "general"]
    pairs: list[tuple[str, str]] = []
    for name in names:
        pairs.extend((text, answer.format()) for text, answer in SKILL_EXAMPLES[name][language])
    return pairs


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
    examples = "\n".join(f"  {text}  ->  {plan}" for text, plan in examples_for(language, active_skills))

    from app.agent.skills import ALL

    skill_lines: list[str] = []
    selected = set(active_skills or [])
    for skill in ALL:
        mark = "->" if skill.name in selected else "  "
        skill_lines.append(f"{mark} {skill.name}: {skill.description}")
        if skill.name in selected:
            skill_lines.append(f"    {skill.body}")
    skills_section = "\n".join(skill_lines) or "(none)"

    return static_block(language) + TURN_TEMPLATE.format(
        skills=skills_section,
        examples=examples,
        setup=_setup_section(shop_context),
        shop=json.dumps(shop_context, ensure_ascii=False, indent=2),
        tools=json.dumps(tool_docs, ensure_ascii=False, indent=2),
    )
