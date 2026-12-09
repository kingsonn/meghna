"""Reading shop talk the way the owner says it: numbers, units and prices, without a model.

The reasoning model is good at deciding *what* to do and unreliable at *numbers*: asked for a stock
line it drops the price, writes "₹50" as 50, or ignores "dedh kilo". This module parses the raw
transcript deterministically and its values win over the model's, so a spoken line like
"do kilo cheeni pachaas rupaye kilo" always ends up as 2 kg of sugar at ₹50/kg.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_WORDS: dict[str, int] = {
    # Hindi / Marathi, Latin and Devanagari spellings the transcription services send back.
    "ek": 1, "एक": 1, "one": 1,
    "do": 2, "दो": 2, "don": 2, "two": 2,
    "teen": 3, "तीन": 3, "tin": 3, "three": 3,
    "char": 4, "chaar": 4, "चार": 4, "four": 4,
    "paanch": 5, "panch": 5, "पांच": 5, "पाच": 5, "five": 5,
    "chhe": 6, "che": 6, "chah": 6, "cheh": 6, "छह": 6, "सहा": 6, "six": 6,
    "saat": 7, "sat": 7, "सात": 7, "seven": 7,
    "aath": 8, "ath": 8, "आठ": 8, "eight": 8,
    "nau": 9, "नौ": 9, "नऊ": 9, "nine": 9,
    "das": 10, "दस": 10, "ten": 10,
    "gyarah": 11, "barah": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
    "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19,
    "bees": 20, "बीस": 20, "twenty": 20,
    "pachees": 25, "पच्चीस": 25,
    "tees": 30, "तीस": 30, "thirty": 30,
    "chalees": 40, "chalis": 40, "चालीस": 40, "forty": 40,
    "pachaas": 50, "pachas": 50, "pachah": 50, "pachash": 50, "पचास": 50, "fifty": 50,
    "saath": 60, "साठ": 60, "sixty": 60,
    "sattar": 70, "सत्तर": 70, "seventy": 70,
    "assi": 80, "अस्सी": 80, "eighty": 80,
    "nabbe": 90, "नब्बे": 90, "ninety": 90,
    "sau": 100, "सौ": 100, "hundred": 100,
}
# "ek sau pachaas" is 150; 100 multiplies the number before it.
_HUNDRED = {"sau", "सौ", "hundred"}

# halF and a half units, folded into the unit below so "dedh kilo" is 1500 g.
_FRACTIONS: dict[str, float] = {
    "aadha": 0.5, "adha": 0.5, "आधा": 0.5, "अर्धा": 0.5,
    "dedh": 1.5, "डेढ़": 1.5, "दीड": 1.5,
    "dhai": 2.5, "ढाई": 2.5, "अढीच": 2.5,
}

_UNITS: dict[str, str] = {
    "kilo": "kg", "kilos": "kg", "kg": "kg", "kgs": "kg", "kilogram": "kg",
    "किलो": "kg", "किलोग्राम": "kg", "किलोचे": "kg",
    "gram": "g", "grams": "g", "gm": "g", "g": "g", "gr": "g", "ग्राम": "g",
    "litre": "litre", "liter": "litre", "ltr": "litre", "litres": "litre", "l": "litre", "लीटर": "litre",
    "ml": "ml", "millilitre": "ml", "मिली": "ml",
    "packet": "packet", "packets": "packet", "pkt": "packet", "paket": "packet", "पैकेट": "packet",
    "pack": "packet", "packs": "packet",
    "piece": "pc", "pieces": "pc", "pc": "pc", "pcs": "pc", "nag": "pc", "नग": "pc",
    "dozen": "dozen", "darjan": "dozen", "darzen": "dozen", "दर्जन": "dozen",
    "box": "box", "dabba": "box", "डिब्बा": "box", "पेटी": "box",
    "peti": "box", "petti": "box",
    "bag": "bag", "bori": "bag", "बोरी": "bag",
    "carton": "carton", "cartons": "carton", "crate": "crate", "crates": "crate",
    "bottle": "bottle", "bottles": "bottle", "बोतल": "bottle", "बाटली": "bottle",
}

# "daal do", "laga do", "kar do": there the "do" is the verb's particle, not the number two.
_PARTICLE_HEADS = {
    "daal", "dal", "डाल", "डालो", "laga", "lagao", "लगा", "लगाओ", "kar", "karo", "कर", "करो",
    "rakh", "rakho", "रख", "रखो", "de", "dena", "दे", "देना", "le", "lo", "ले", "लो",
    "bata", "batao", "बता", "बताओ",
}
_PARTICLES = {"do", "दो"}

_CURRENCY = {"rupaye", "rupee", "rupees", "rs", "rupiya", "रुपये", "रुपया", "रुपए", "₹", "inr"}

# Words that carry no product name.
_FILLER = {
    "hai", "he", "hain", "ha", "आहे", "आहेत", "है", "हैं", "ka", "ki", "ke", "का", "की", "के",
    "mein", "me", "में", "का", "and", "aur", "और", "ani", "आणि", "plus", "also", "bhi", "भी",
    "stock", "स्टॉक", "samaan", "saman", "सामान", "maal", "माल", "rakha", "rakhe", "रखा",
    "add", "jodo", "jod", "जोड़ो", "जोडा", "karo", "करो", "please", "daal", "dal", "डालो",
    "laga", "lagao", "lagado", "लगाओ", "लगा",
    "of", "the", "a", "an", "per", "प्रति", "kilo", "kilos", "kg",
    "wala", "wali", "vale", "wale", "वाला", "वाली",
}

_SPLIT = re.compile(r"[,;।\n]|(?:^|\s)(?:aur|और|ani|आणि|and)(?:\s|$)")
_TOKEN = re.compile(r"[0-9]+(?:\.[0-9]+)?|[^\s,;।]+")


@dataclass(frozen=True)
class SpokenItem:
    name: str
    quantity: int
    unit: str
    price_paise: int


def parse_number(text: str) -> int | None:
    """The first number in a short answer, digits or words: "bees rupaye" -> 20."""
    tokens = _tokens(_norm(text))
    for index in range(len(tokens)):
        found = _number_at(tokens, index)
        if found is not None:
            return int(found[0])
    return None


def _norm(text: str) -> str:
    return text.translate(_DIGITS).lower().replace("₹", " ₹ ").replace("रु.", " rupaye ")


def _tokens(text: str) -> list[str]:
    return [token for token in _TOKEN.findall(text) if token]


def _number_at(tokens: list[str], index: int, *, allow_words: bool = True) -> tuple[float, int] | None:
    """Read a number starting at `index`; returns (value, tokens consumed)."""
    if index >= len(tokens):
        return None
    token = tokens[index]
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", token):
        return float(token), 1
    if not allow_words:
        return None
    if token in _FRACTIONS:
        return _FRACTIONS[token], 1
    if token not in _WORDS:
        return None
    total = float(_WORDS[token])
    consumed = 1
    # "ek sau pachaas", "do sau"
    while index + consumed < len(tokens) and tokens[index + consumed] in _HUNDRED:
        total *= 100
        consumed += 1
        nxt = _number_at(tokens, index + consumed, allow_words=True)
        if nxt and nxt[1] <= 2 and nxt[0] < 100:
            total += nxt[0]
            consumed += nxt[1]
        break
    return total, consumed


def _unit_after(tokens: list[str], index: int) -> str | None:
    if index < len(tokens) and tokens[index] in _UNITS:
        return _UNITS[tokens[index]]
    return None


def _price_paise(value: float) -> int:
    """Shop talk is in rupees; everything on the wire and in the database is integer paise."""
    return int(round(value * 100))


def parse_line(segment: str) -> SpokenItem | None:
    """One spoken line of stock into a name, quantity, unit and price. None when it is not one."""
    tokens = _tokens(_norm(segment))
    if not tokens:
        return None
    quantity = 0.0
    unit: str | None = None
    price: float | None = None
    names: list[str] = []
    numbers_seen = 0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _CURRENCY:
            index += 1
            continue
        if token in _UNITS:
            if unit is None:
                unit = _UNITS[token]
            index += 1
            continue
        if token in _PARTICLES and index > 0 and tokens[index - 1] in _PARTICLE_HEADS:
            index += 1
            continue
        number = _number_at(tokens, index)
        if number:
            numbers_seen += 1
            value, consumed = number
            after = index + consumed
            next_unit = _unit_after(tokens, after)
            next_token = tokens[after] if after < len(tokens) else ""
            if next_unit and quantity == 0 and price is None:
                # "2 kilo", "dedh kilo": a quantity, the unit is right after it.
                quantity = value
                unit = next_unit
                index = after + 1
                continue
            if next_token in _CURRENCY:
                price = value
                index = after + 1
                continue
            if next_token in {"paise", "पैसे"} and price is not None:
                index = after + 1
                continue
            if quantity == 0:
                # A bare number before the item name is still a quantity ("do cheeni").
                quantity = value
                index = after
                continue
            if price is None:
                price = value
                index = after
                continue
            index = after
            continue
        if token not in _FILLER and not re.fullmatch(r"[0-9.]+", token):
            names.append(token)
        index += 1
    name = " ".join(names).strip()
    if not name or not numbers_seen:
        # "namaste kaise ho" is not a stock line; only numbers make one.
        return None
    # A fractional quantity in a big unit belongs in the small one: 1.5 kg -> 1500 g.
    if quantity and quantity != int(quantity) and unit in {"kg", "litre", "l"}:
        if unit == "kg":
            quantity, unit = round(quantity * 1000), "g"
        else:
            quantity, unit = round(quantity * 1000), "ml"
    return SpokenItem(
        name=name,
        quantity=int(quantity),
        unit=unit or "pc",
        price_paise=_price_paise(price) if price else 0,
    )


def parse_stock_lines(text: str) -> list[SpokenItem]:
    """Every stock line in one utterance. Empty when nothing parseable was said."""
    if not text or not text.strip():
        return []
    items: list[SpokenItem] = []
    for segment in _SPLIT.split(_norm(text)):
        item = parse_line(segment or "")
        if item and (item.name or item.price_paise):
            items.append(item)
    return items


_LATIN: dict[str, str] = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ए": "e", "ऐ": "ai",
    "ओ": "o", "औ": "au", "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "च": "ch", "छ": "chh",
    "ज": "j", "झ": "jh", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t",
    "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh",
    "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s",
    "ह": "h", "ळ": "l", "ड़": "r", "ढ़": "rh", "ज़": "z", "फ़": "f", "क़": "k",
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
    "ं": "n", "ँ": "n", "ः": "h", "्": "", "ॐ": "om",
}


def _fold(name: str) -> str:
    """The same product name is spelled in Devanagari by one service and Latin by another."""
    folded = "".join(_LATIN.get(char, char) for char in name.strip().lower())
    return re.sub(r"[^a-z0-9]", "", folded)


_GREETINGS = {
    "namaste", "namaskar", "नमस्ते", "नमस्कार", "hello", "hi", "hey", "salaam",
    "सलाम", "ram", "राम", "jai", "जय", "good", "morning", "evening", "afternoon", "gud",
}

# Words that may sit around a greeting in a pure hello ("namaste ji", "arre namaste", "hi there").
_GREETING_FILLERS = {
    "ji", "जी", "bhai", "भाई", "sir", "madam", "meghna", "मेघना", "there", "yaar", "यार",
    "are", "arre", "अरे", "oye", "oy", "to", "तो", "na", "ना",
}


def says(text: str, phrases: tuple[str, ...] | list[str]) -> bool:
    """Whether the owner said one of these, on word boundaries.

    "ho" must not fire on "hoga", "ha" must not fire on "sujhav", and the phrase "kar do" must not
    fire on "kar doge": a phrase matches only its exact run of whole words.
    """
    tokens = _tokens(_norm(text or ""))
    if not tokens:
        return False
    said = f" {' '.join(tokens)} "
    for phrase in phrases:
        parts = _tokens(_norm(phrase))
        if parts and f" {' '.join(parts)} " in said:
            return True
    return False


def detect_small_talk(text: str) -> str | None:
    """Whether a turn is just conversation ("namaste", "kaise ho"), so the answer can be human.

    Returns 'greeting', 'howareyou' or None. A turn with numbers in it is a shop statement, never
    small talk, even when it opens with a greeting. A greeting counts only when the whole turn is
    hello talk (plus fillers like "ji"): "bas itna hi" is a shelf statement, because "hi" there is
    the Hindi particle, not the English hello, and answering it with the intro strands a Hinglish
    owner in setup for ever.
    """
    if not text or not text.strip() or parse_stock_lines(text):
        return None
    tokens = _tokens(_norm(text))
    if set(tokens) & {"kaise", "कैसे", "कैसी", "haal", "हाल", "halchal", "how"}:
        return "howareyou"
    if not tokens or not set(tokens) <= (_GREETINGS | _GREETING_FILLERS):
        return None
    return "greeting" if set(tokens) & _GREETINGS else None


def _same_name(left: str, right: str) -> bool:
    left, right = _fold(left), _fold(right)
    if not left or not right:
        return False
    if left in right or right in left:
        return True
    return SequenceMatcher(None, left, right).ratio() >= 0.62


def merge_stock(model_items: list[dict], transcript: str) -> list[dict]:
    """Spoken values fill what the model left out, and lines the model missed are kept.

    The model decides which tool and which products; the transcript decides the numbers, because
    it is the only faithful record of what the owner said.
    """
    parsed = parse_stock_lines(transcript)
    merged: list[dict] = []
    for item in model_items:
        line = dict(item)
        for spoken in parsed:
            if _same_name(line.get("name", ""), spoken.name):
                if not line.get("quantity"):
                    line["quantity"] = spoken.quantity
                if not line.get("price_paise"):
                    line["price_paise"] = spoken.price_paise
                if (line.get("unit") or "pc") == "pc" and spoken.unit != "pc":
                    line["unit"] = spoken.unit
                break
        merged.append(line)
    for spoken in parsed:
        if not any(_same_name(line.get("name", ""), spoken.name) for line in merged):
            merged.append(
                {"name": spoken.name, "quantity": spoken.quantity, "unit": spoken.unit, "price_paise": spoken.price_paise}
            )
    return merged


# ---- Shared words: ordinals and pack sizes --------------------------------------------------
# Both the parked-answer path and the setup draft resolve "doosra" here, so one sentence means the
# same thing whichever question is open.

ORDINALS: dict[str, int] = {
    "pehla": 0, "pehle": 0, "pahla": 0, "first": 0, "पहला": 0, "पहले": 0, "पहिला": 0,
    "doosra": 1, "doosre": 1, "dusra": 1, "dusre": 1, "doosri": 1, "second": 1,
    "दूसरा": 1, "दूसरे": 1, "दुसरा": 1, "दुसऱ्या": 1,
    "teesra": 2, "tisra": 2, "third": 2, "तीसरा": 2, "तिसरा": 2,
    "chauta": 3, "fourth": 3, "चौथा": 3,
}


def ordinal(text: str) -> int | None:
    """Which one the owner means, 0-based: "doosra wala" → 1. None when no place is named."""
    lowered = (text or "").lower()
    for word, index in ORDINALS.items():
        if word in lowered:
            return index
    return None


def spoken_pack(text: str) -> tuple[int | None, str] | None:
    """A pack word as it was counted: "2 dozen soap" → (2, "dozen"), "dozen soap" → (None, "dozen").

    The count is only read when it sits immediately before the pack word, so "soap do" (the
    imperative "give") and a bare "dozen" stay what they are.
    """
    from app.services import units

    tokens = re.findall(r"[a-z\u0900-\u097F]+|\d+", (text or "").lower())
    for index, token in enumerate(tokens):
        phrase = token
        label = units.pack_label(phrase) or (
            units.pack_label(" ".join(tokens[index : index + 2])) if index + 1 < len(tokens) else None
        )
        if label is None:
            # A weight or volume ("do kilo") is not a pack; it converts only against a small base unit.
            label = phrase if units.measure_factor(phrase) else None
            if label is None and index + 1 < len(tokens):
                longer = " ".join(tokens[index : index + 2])
                label = longer if units.measure_factor(longer) else None
        if label is None:
            continue
        count = None
        if index > 0:
            previous = tokens[index - 1]
            if previous.isdigit():
                count = int(previous)
            elif previous in _WORDS:
                count = _WORDS[previous]
        return count, label
    return None
