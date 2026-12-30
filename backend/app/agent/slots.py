"""The setup slot queue: one durable list of things going on the shelf, with one open question.

Both voices feed it — a spoken batch and a shelf photo — and the setup turn asks exactly one field
of one item at a time (name, then quantity and unit, then price). The queue lives in the
`catalog_batch` draft, so a restart, a second worker or a photo taken out of order loses nothing.
"""

from __future__ import annotations

import re
from copy import deepcopy

from sqlalchemy.orm import Session

from app import lexicon, messages, spoken
from app.agent import drafts
from app.services import units

KIND = "catalog_batch"
# Three slots per item, never more: a name, a quantity with its unit, a price.
FIELDS = ("name", "quantity", "price")

_DROP_WORDS = ("hata", "hatao", "nikal", "nikaal", "remove", "delete", "हटा", "हटाओ", "काढ")
# "sab", "all" — the words that make a drop mean the whole draft instead of one line.
_BULK_WORDS = frozenset({"sab", "sabh", "sabhi", "sagle", "all", "सब", "सभी", "सगळ", "सर्व", "everything"})
_BULK_PHRASES = ("yeh sab", "ye sab", "yeh saara", "ye saara", "sab samaan", "sab saman", "सारा सामान", "सगळं",
                 "यह सब", "ये सब", "सब सामान", "सगळं सामान")
_SOURCE_WORDS = {
    "camera": ("camera", "photo", "tasveer", "फोटो", "कैमरा", "कॅमेरा", "shelf", "baghun", "बघून"),
    "voice": ("bol", "bolo", "bata", "batao", "sun", "बोल", "बता", "सांग"),
}


def load(db: Session, shop_id: int) -> dict:
    row = drafts.get_open(db, shop_id, KIND)
    payload = deepcopy(row.payload or {}) if row is not None else {}
    payload.setdefault("items", [])
    payload.setdefault("ask", None)
    payload.setdefault("source_ask", False)
    return payload


def save(db: Session, shop_id: int, payload: dict) -> None:
    drafts.put(db, shop_id, KIND, payload)


def folded(name: str) -> str:
    return re.sub(r"[^0-9a-z\u0900-\u097F]+", " ", (name or "").lower()).strip()


def same_item(one: str, other: str) -> bool:
    """True when two names are one thing said twice, in either script or with a word missing.

    "पोहा" is the poha already queued as "HIGH IN FIBRE Poha", and "jam jar" is the "जैम जार" waiting
    for its price: the same key, or one name's words sitting inside the other's.
    """
    first, second = spoken.name_key(one), spoken.name_key(other)
    if not first or not second:
        return False
    if first == second:
        return True
    left, right = set(first.split()), set(second.split())
    return bool(left) and bool(right) and (left <= right or right <= left)


def not_a_name() -> frozenset[str]:
    """Words that talk about the list itself — "nahi", "haan", "photo", "bas" — never a shelf item."""
    words: set[str] = set(_SOURCE_WORDS["camera"]) | set(_DROP_WORDS) | set(_BULK_PHRASES)
    for kind in ("reject", "confirm", "counter", "closing"):
        words |= set(lexicon.phrases(kind))
    return frozenset(folded(word) for word in words if folded(word))


def said_in(name: str, transcript: str) -> bool:
    """True when the owner's own words in this turn carry the item's name, in either script.

    "अंडे" said as "ande", "पोहा" as "poha": every word of the name has to be in the sentence. A name
    nobody said this turn is the answer to an open question or the model's addition, never stock.
    """
    said_words = set(folded(transcript).split())
    said_keys = {spoken.name_key(word) for word in said_words}
    for word in folded(name).split():
        if word not in said_words and spoken.name_key(word) not in said_keys:
            return False
    return True




def _merge_line(db: Session, shop_id: int, target: dict, line: dict, source: str) -> None:
    name = (line.get("name") or "").strip()
    if not name:
        return
    quantity = int(line.get("quantity") or 0)
    unit = (line.get("unit") or "pc").strip().lower()
    price = int(line.get("price_paise") or 0)

    label = units.pack_label(unit)
    pack = None
    if label:
        known = units.fixed_factor(label) or _stored_factor(db, shop_id, label)
        if known is None:
            pack, unit = label, "pc"
        else:
            factor, base = known
            quantity, unit = units.convert(quantity, label, factor, base)

    # A line that repeats an item to change one field must never blank the fields it did not mention:
    # "sugar ka rate 45" arriving without a quantity used to set the quantity to zero.
    if quantity <= 0:
        quantity = int(target.get("quantity") or 0)
        unit = target.get("unit") or unit
    elif line.get("add") and int(target.get("quantity") or 0):
        quantity += int(target.get("quantity") or 0)
    target.update(
        {
            "name": name,
            "quantity": quantity,
            "unit": unit,
            "price_paise": price if price > 0 else int(target.get("price_paise") or 0),
            "pack": pack if pack is not None else target.get("pack"),
            "alias": (line.get("alias") or "").strip() or target.get("alias") or "",
            "source": source,
        }
    )
    target.setdefault("asked", [])


def _stored_factor(db: Session, shop_id: int, label: str) -> tuple[int, str] | None:
    row = units.factor_for(db, shop_id, label)
    if row is None:
        return None
    return row.factor, row.base_unit


def merge(db: Session, shop_id: int, lines: list[dict], source: str) -> dict:
    """Add or update spoken/seen lines, one entry per product name."""
    payload = load(db, shop_id)
    by_name = {folded(item.get("name") or ""): item for item in payload["items"]}
    for line in lines:
        key = folded(line.get("name") or "")
        if not key:
            continue
        item = by_name.get(key)
        if item is None:
            item = {"name": (line.get("name") or "").strip(), "quantity": 0, "unit": "pc",
                    "price_paise": 0, "pack": None, "alias": "", "source": source, "asked": []}
            payload["items"].append(item)
            by_name[key] = item
        _merge_line(db, shop_id, item, line, source)
    save(db, shop_id, payload)
    return payload


def complete(payload: dict) -> bool:
    return bool(payload.get("items")) and all(
        item.get("price_paise") and item.get("quantity") and not item.get("pack")
        for item in payload["items"]
    )


def priced_items(payload: dict) -> list[dict]:
    return [
        {"name": item["name"], "quantity": int(item["quantity"]), "unit": item["unit"],
         "price_paise": int(item["price_paise"]), "alias": item.get("alias") or ""}
        for item in payload["items"]
        if item.get("price_paise") and item.get("quantity") and not item.get("pack")
    ]


def queued_lines(payload: dict) -> list[dict]:
    """Every line on the queue, priced or not, with the one field it is still missing.

    `priced_items` is what will go on the shelf; this is what the owner is in the middle of saying.
    "3 notebook, 50 pen" before any price is two lines on the list, not an empty shelf, and the
    setup prompt has to see them as such.
    """
    lines = []
    for item in payload.get("items") or []:
        if item.get("pack"):
            missing = "pack"
        elif not item.get("quantity"):
            missing = "quantity"
        elif not item.get("price_paise"):
            missing = "price"
        else:
            missing = None
        lines.append(
            {
                "name": item.get("name") or "",
                "quantity": int(item.get("quantity") or 0),
                "unit": item.get("unit") or "pc",
                "price_paise": int(item.get("price_paise") or 0),
                "missing": missing,
            }
        )
    return lines


def _next_slot(payload: dict) -> dict | None:
    for index, item in enumerate(payload.get("items") or []):
        if item.get("pack"):
            return {"item": index, "field": "pack"}
        if not item.get("quantity"):
            return {"item": index, "field": "quantity"}
        if not item.get("price_paise"):
            return {"item": index, "field": "price"}
    return None


def pending(payload: dict) -> dict | None:
    return payload.get("ask") or None


def price_group(payload: dict) -> list[dict]:
    """Accept up to four volunteered camera prices without skipping a quantity or pack question."""
    group = []
    for item in payload["items"]:
        if item.get("pack") or not item.get("quantity"):
            break
        if item.get("price_paise"):
            continue
        if item.get("source") != "camera":
            break
        group.append(item)
        if len(group) == 4:
            break
    return group


def _question(payload: dict, slot: dict, language: str) -> str:
    item = payload["items"][slot["item"]]
    if slot["field"] == "price" and item.get("source") == "camera":
        return messages.setup_ask_mrp(item["name"], language)
    if slot["field"] == "pack":
        return messages.setup_ask_pack(label=item["pack"], language=language)
    if slot["field"] == "quantity":
        return messages.setup_ask_quantity(name=item["name"], language=language)
    return messages.setup_ask_price(name=item["name"], language=language)


def pending_question(payload: dict, language: str) -> str | None:
    """The queue's one open question, without moving the ask the next turn will fill."""
    slot = _next_slot(payload)
    if slot is None:
        return None
    return _question(payload, slot, language)


def ask_next(db: Session, shop_id: int, language: str) -> str | None:
    """Set and speak the one missing field; None when the batch is complete."""
    payload = load(db, shop_id)
    slot = _next_slot(payload)
    payload["ask"] = slot
    save(db, shop_id, payload)
    if slot is None:
        return None
    return _question(payload, slot, language)


def read_back(payload: dict, language: str) -> str:
    return messages.read_back_setup_stock(items=priced_items(payload), language=language)


def _number(text: str) -> int | None:
    return spoken.parse_number(text)


_UNIT_WORDS = {
    "बोतल": "bottle", "बाटली": "bottle", "पैकेट": "packet", "पाकीट": "packet",
    "डिब्बा": "box", "किलो": "kg", "ग्राम": "g", "लीटर": "litre", "लिटर": "litre",
}


def _named_unit(text: str) -> str:
    for token in folded(text).split():
        unit = lexicon.unit_words().get(token, token)
        if unit in units.COUNT_UNITS or units.pack_label(unit):
            return unit
    for word, unit in _UNIT_WORDS.items():
        if word in text:
            return unit
    return "pc"


_PRICE_WORDS = {
    "mrp", "m.r.p", "एमआरपी", "एम", "आर", "पी", "आहे", "रुपयांचा", "rupee", "rupees", "rupaye", "rupaya", "rs", "paisa", "paise", "pais", "only", "each",
    "रुपये", "रुपया", "रुपए", "पैसे", "पैसा", "रुपयांचे",
}
_FILLER = {
    "a", "an", "ka", "ke", "ki", "me", "hai", "hain", "hoga", "hogi", "per", "par", "rate", "price",
    "karo", "kar", "kardo", "do", "de", "dedo", "rakho", "lagao", "likho", "set", "make", "only",
    "का", "के", "की", "में", "है", "हैं", "प्रति", "दर", "किंमत", "करो", "कर", "दो", "डालो", "लिखो",
}


def _is_value_token(token: str) -> bool:
    token = token.strip("।.!?")
    if spoken.parse_number(token) is not None:
        return True
    if token in _PRICE_WORDS or token in _FILLER:
        return True
    if token in _UNIT_WORDS or token in units.COUNT_UNITS:
        return True
    return bool(lexicon.unit_words().get(token))


def answer_shaped(text: str) -> bool:
    """True when the whole turn is the value the open question asked for — "bees", "24 rupaye kilo".

    A sentence that merely contains a number ("aadha packet hata do", "yeh sab hatao, sirf cheeni")
    is not an answer to "what is its rate?": that turn belongs to the planner, and this reader is
    only the fallback when the planner had nothing to say about the slot.
    """
    tokens = [token for token in re.findall(r"[^\s,;।]+", text.lower()) if token not in ("₹",)]
    if not tokens or len(tokens) > 8:
        return False
    if spoken.parse_number(text) is None:
        return False
    return all(_is_value_token(token) for token in tokens)


def price_paise(text: str) -> int | None:
    """Parse one amount without truncating decimal rupees or accepting a second amount."""
    text = spoken.ungroup_stock_amounts(text.lower().strip(" ।!?").rstrip("."))
    if re.search(r"[-−]|(?<!\d)\.\d|\d[.]\d{3,}", text):
        return None
    amounts = spoken.answer_numbers(text)
    if len(amounts) != 1:
        return None
    value = amounts[0]
    paise = bool(re.search(r"pais|पैसे|पैसा", text))
    if not 0 < value <= (10_000_000 if paise else 100_000):
        return None
    if paise and not value.is_integer():
        return None
    return round(value if paise else value * 100) or None


def exceeds_price_limit(text: str, *, asking_price: bool) -> bool:
    normalized = spoken.ungroup_stock_amounts(text.lower())
    if re.search(r"pais|पैसे|पैसा", normalized):
        return False
    if asking_price and answer_shaped(normalized):
        return any(value > 100_000 for value in spoken.answer_numbers(normalized))
    return any(
        float(match[1]) > 100_000
        for match in re.finditer(r"(?:₹\s*|rs\.?\s*|(?=\d+(?:\.\d+)?\s*(?:रुप|rupee|rupay)))(\d+(?:\.\d+)?)", normalized)
    )


def price_reply(db: Session, shop_id: int, payload: dict, text: str) -> bool | None:
    """True for an accepted list, False for an invalid list, None for another command."""
    if (pending(payload) or {}).get("field") != "price":
        return None
    normalized = text.lower().strip(" ।,;!?").rstrip(".")
    # A thousands separator is not a second price. Spoken lists use a pause or conjunction.
    normalized = spoken.ungroup_stock_amounts(normalized)
    parts = re.split(r"[,;।]|\s+(?:and|aur|और|आणि)\s+", normalized)
    if not all(answer_shaped(part.strip()) for part in parts if part.strip()):
        return None
    group = price_group(payload) or [payload["items"][pending(payload)["item"]]]
    prices = [price_paise(part) for part in parts]
    if len(parts) > 1 and re.search(r"pais|पैसे|पैसा", text.lower()):
        return False  # "20 rupees and 50 paise" is not two product prices
    if len(prices) > len(group) or not all(prices):
        return False
    for item, price in zip(group, prices):
        item["price_paise"] = price
        item.setdefault("asked", []).append("price")
    payload["ask"] = None
    save(db, shop_id, payload)
    return True


def answer(db: Session, shop_id: int, text: str, language: str) -> tuple[bool, str | None]:
    """Fill the open slot from one short answer. (handled, next question or read-back)."""
    payload = load(db, shop_id)
    slot = pending(payload)
    if slot is None:
        return False, None
    if slot["field"] == "price":
        if not price_reply(db, shop_id, payload, text):
            return False, None
        return True, ask_next(db, shop_id, language) or read_back(payload, language)
    item = payload["items"][slot["item"]]
    value = _number(text)
    if not value or value > 100_000:
        return False, None

    if slot["field"] == "pack":
        if int(item["quantity"]) * value > 100_000:
            return True, pending_question(payload, language)
        base = _named_unit(text)
        units.remember(db, shop_id, item["pack"], base, value)
        item["quantity"] = int(item["quantity"]) * value
        item["unit"] = base
        item["pack"] = None
    elif slot["field"] == "quantity":
        item["quantity"] = value
        parsed = spoken.parse_stock_lines(text)
        unit = parsed[0].unit if parsed and parsed[0].unit != "pc" else _named_unit(text)
        label = units.pack_label(unit)
        if label:
            known = units.fixed_factor(label) or _stored_factor(db, shop_id, label)
            if known is None:
                item["pack"], item["unit"] = label, "pc"
            else:
                item["quantity"], item["unit"] = units.convert(value, label, known[0], known[1])
        else:
            item["unit"] = unit

    item.setdefault("asked", []).append(slot["field"])
    payload["ask"] = None
    save(db, shop_id, payload)
    if complete(payload):
        return True, read_back(payload, language)
    return True, ask_next(db, shop_id, language)


_CLAUSE_SPLIT = re.compile(r"(?:[,;।]|\s+aur\s+|\s+और\s+|\s+and\s+)")


def _clauses(lowered: str) -> list[str]:
    """One sentence can carry two corrections: the price of one item and the drop of another."""
    return [part.strip() for part in _CLAUSE_SPLIT.split(lowered) if part.strip()]


def names_new_items(db: Session, shop_id: int, transcript: str) -> bool:
    """True when the sentence lists stock the parked read-back did not already cover."""
    payload = load(db, shop_id)
    parked = {folded(item.get("name")) for item in payload.get("items") or []}
    for line in spoken.parse_stock_lines(transcript):
        name = folded(line.name)
        if not name:
            continue
        if not any(other and (name in other or other in name) for other in parked):
            return True
    return False


def edit(
    db: Session,
    shop_id: int,
    transcript: str,
    language: str,
    *,
    parked_index: int | None = None,
) -> str | None:
    """Corrections to the queue: "biscuit hata do", "doosre wale ka rate 25".

    `parked_index` is the item the open question is about, used when the sentence names no place:
    "rate 28 karo" while the queue is asking item 2's price edits item 2.

    Each clause picks its own target, so "doosre wale ka rate 25 karo, aur biscuit hata do" prices
    the second item and drops the biscuit instead of dropping the second item.
    """
    payload = load(db, shop_id)
    if not payload["items"]:
        return None
    lowered = transcript.lower()
    replies: list[str] = []
    # Prices first: a drop moves the indices the other clauses were resolved against.
    for clause in _clauses(lowered):
        marker = re.search(r"(rate|price|daam|भाव|रेट|दाम|किंमत|\bmrp\b|एम\s*आर\s*पी)", clause)
        if not marker:
            continue
        target = _target_index(payload, clause, parked_index)
        # The words after "rate" carry the amount: "doosre wale ka rate pachhees" must not read as 2.
        amount = clause[marker.end():].strip() or clause[:marker.start()]
        price = price_paise(amount)
        if target is None or not price:
            continue
        item = payload["items"][target]
        item["price_paise"] = price
        payload["ask"] = None
        replies.append(
            messages.setup_price_changed(name=item["name"], price_paise=item["price_paise"], language=language)
        )
    for clause in _clauses(lowered):
        if not any(word in clause for word in _DROP_WORDS):
            continue
        # "remove my glasses" cannot drop the product currently being priced.
        direct = {"remove it", "delete it", "remove this", "hata do", "हटा दो", "हे काढ"}
        fallback = parked_index if folded(lowered) in direct else None
        target = _target_index(payload, clause, fallback)
        # "नहीं, वो सब हटा दो" names no item and means the whole batch: the owner changed his mind
        # about what he just said, and one silent no-op left the wrong two teas on the shelf.
        if target is None and set(clause.split()) & _BULK_WORDS:
            count = len(payload["items"])
            payload["items"] = []
            payload["ask"] = None
            replies.append(messages.setup_cleared(count=count, language=language))
            break
        if target is None:
            replies.append({
                "en": "I couldn't identify which item to remove. Say its name or position.",
                "hi": "कौन सा सामान हटाना है, उसका नाम या नंबर बताइए।",
                "mr": "कोणती वस्तू काढायची ते नाव किंवा क्रमांक सांगा.",
            }[language])
            continue
        dropped = payload["items"].pop(target)
        payload["ask"] = None
        replies.append(messages.setup_item_dropped(name=dropped["name"], language=language))
    if not replies:
        return None
    save(db, shop_id, payload)
    return " ".join(replies)


def _target_index(payload: dict, lowered: str, parked_index: int | None = None) -> int | None:
    spoken_index = spoken.ordinal(lowered)
    if spoken_index is not None:
        return spoken_index if 0 <= spoken_index < len(payload["items"]) else None
    words = set(folded(lowered).split())
    keys = {spoken.name_key(word) for word in words if len(word) >= 3}
    matches = []
    for index, item in enumerate(payload["items"]):
        name = folded(item["name"])
        if name and f" {name} " in f" {folded(lowered)} ":
            return index
        if any(len(word) >= 3 and not word.isdigit() and
               (word in words or (len(spoken.name_key(word)) >= 2 and spoken.name_key(word) in keys))
               for word in name.split()):
            matches.append(index)
    if matches:
        return matches[0] if len(matches) == 1 else None
    if parked_index is not None and parked_index < len(payload["items"]):
        return parked_index
    return None


def wants_source(text: str) -> bool:
    lowered = text.lower()
    return any(phrase in lowered for phrase in _BULK_PHRASES)


def source_of(text: str) -> str | None:
    lowered = text.lower()
    for source, words in _SOURCE_WORDS.items():
        if any(word in lowered for word in words):
            return source
    return None


def clear(db: Session, shop_id: int) -> None:
    drafts.mark(db, shop_id, KIND, "confirmed")
