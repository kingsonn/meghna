"""Reading shop talk the way the owner says it: numbers, units and prices, without a model.

The reasoning model is good at deciding *what* to do and unreliable at *numbers*: asked for a stock
line it drops the price, writes "₹50" as 50, or ignores "dedh kilo". This module parses the raw
transcript deterministically and its values win over the model's, so a spoken line like
"do kilo cheeni pachaas rupaye kilo" always ends up as 2 kg of sugar at ₹50/kg.
"""

import re

from app import lexicon
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_WORDS: dict[str, int] = {
    # Hindi / Marathi, Latin and Devanagari spellings the transcription services send back.
    "ek": 1, "एक": 1, "one": 1,
    "do": 2, "दो": 2, "don": 2, "two": 2,
    "teen": 3, "तीन": 3, "tin": 3, "three": 3,
    "char": 4, "chaar": 4, "चार": 4, "four": 4,
    "paanch": 5, "panch": 5, "पांच": 5, "पाँच": 5, "पाच": 5, "five": 5,
    "chhe": 6, "che": 6, "chah": 6, "cheh": 6, "छह": 6, "सहा": 6, "six": 6,
    "saat": 7, "sat": 7, "सात": 7, "seven": 7,
    "aath": 8, "ath": 8, "आठ": 8, "eight": 8,
    "nau": 9, "नौ": 9, "नऊ": 9, "nine": 9,
    "das": 10, "दस": 10, "ten": 10,
    "gyarah": 11, "barah": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
    "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19,
    "bees": 20, "बीस": 20, "twenty": 20,
    "pachees": 25, "pachhees": 25, "pachis": 25, "पच्चीस": 25,
    "tees": 30, "तीस": 30, "thirty": 30,
    "chalees": 40, "chalis": 40, "चालीस": 40, "forty": 40,
    "pachaas": 50, "pachas": 50, "pachah": 50, "pachash": 50, "पचास": 50, "pannas": 50, "पन्नास": 50, "fifty": 50,
    "pachaanve": 95, "pachanve": 95, "पचानवे": 95, "पंचानवे": 95,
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

_UNITS: dict[str, str] = lexicon.unit_words()

# 11-99 in Devanagari, which is what Sarvam hands over for Hindi and Marathi. Without these the
# price word sticks to the product name ("आटा अठारह") and a pack answer ("बारह बोतल") parses as
# nothing. Marathi is listed only where its word differs from Hindi.
_WORDS.update({
    "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14, "पंद्रह": 15, "सोलह": 16, "सत्रह": 17,
    "अठारह": 18, "उन्नीस": 19,
    "इक्कीस": 21, "बाईस": 22, "तेईस": 23, "चौबीस": 24, "छब्बीस": 26, "सत्ताईस": 27, "अट्ठाईस": 28,
    "उनतीस": 29,
    "इकतीस": 31, "बत्तीस": 32, "तैंतीस": 33, "चौंतीस": 34, "पैंतीस": 35, "छत्तीस": 36, "सैंतीस": 37,
    "अड़तीस": 38, "उनतालीस": 39,
    "इकतालीस": 41, "बयालीस": 42, "तैंतालीस": 43, "चवालीस": 44, "पैंतालीस": 45, "छियालीस": 46,
    "सैंतालीस": 47, "अड़तालीस": 48, "उनचास": 49,
    "इक्यावन": 51, "बावन": 52, "तिरेपन": 53, "चौवन": 54, "पचपन": 55, "छप्पन": 56, "सत्तावन": 57,
    "अट्ठावन": 58, "उनसठ": 59,
    "इकसठ": 61, "बासठ": 62, "तिरसठ": 63, "चौंसठ": 64, "पैंसठ": 65, "छियासठ": 66, "सड़सठ": 67,
    "अड़सठ": 68, "उनहत्तर": 69,
    "इकहत्तर": 71, "बहत्तर": 72, "तिहत्तर": 73, "चौहत्तर": 74, "पचहत्तर": 75, "छिहत्तर": 76,
    "सतहत्तर": 77, "अठहत्तर": 78, "उन्यासी": 79,
    "इक्यासी": 81, "बयासी": 82, "तिरासी": 83, "चौरासी": 84, "पचासी": 85, "छियासी": 86,
    "सत्तासी": 87, "अट्ठासी": 88, "नवासी": 89,
    "इक्यानवे": 91, "बानवे": 92, "तिरानवे": 93, "चौरानवे": 94, "छियानवे": 96, "सत्तानवे": 97,
    "अट्ठानवे": 98, "निन्यानवे": 99,
    "दहा": 10, "अकरा": 11, "बारा": 12, "तेरा": 13, "चौदा": 14, "पंधरा": 15, "सोळा": 16,
    "सतरा": 17, "अठरा": 18, "एकोणीस": 19, "वीस": 20, "पंचवीस": 25, "एकोणतीस": 29, "चाळीस": 40,
    "एकोणपन्नास": 49, "ऐंशी": 80, "नव्वद": 90, "शंभर": 100,
    "barah": 12, "atharah": 18, "chaudah": 14, "pandrah": 15, "solah": 16, "satrah": 17,
    "unnis": 19, "chalees": 40, "sath": 60, "sattar": 70, "assi": 80,
})

# "daal do", "laga do", "kar do": there the "do" is the verb's particle, not the number two.
_PARTICLE_HEADS = {
    "daal", "dal", "डाल", "डालो", "laga", "lagao", "लगा", "लगाओ", "kar", "karo", "कर", "करो",
    "rakh", "rakho", "रख", "रखो", "de", "dena", "दे", "देना", "le", "lo", "ले", "लो",
    "bata", "batao", "बता", "बताओ", "rehne", "rahne", "रहने", "छोड़", "chhod",
}
_PARTICLES = {"do", "दो"}

_CURRENCY = {"rupaye", "rupee", "rupees", "rs", "rupiya", "रुपये", "रुपया", "रुपए", "₹", "inr"}

# Words that carry no product name.
_FILLER = {
    "hai", "he", "hain", "ha", "आहे", "आहेत", "है", "हैं", "ka", "ki", "ke", "का", "की", "के",
    "mein", "me", "में", "का", "and", "aur", "और", "ani", "आणि", "plus", "also", "bhi", "भी",
    "stock", "स्टॉक", "samaan", "saman", "सामान", "maal", "माल", "rakha", "rakhe", "रखा",
    "add", "ऐड", "jodo", "jod", "जोड़", "जोड", "जोड़ो", "जोडा", "karo", "करो", "please", "daal", "dal", "डालो",
    "laga", "lagao", "lagado", "लगाओ", "लगा",
    "of", "the", "a", "an", "per", "प्रति", "kilo", "kilos", "kg",
    "wala", "wali", "vale", "wale", "वाला", "वाली",
}

_SPLIT = re.compile(r"[,;।\n]|(?:^|\s)(?:aur|और|ani|आणि|and)(?:\s|$)")
_TOKEN = re.compile(r"[0-9]+(?:\.[0-9]+)?|[^\s,;।.!?]+")

# "हाँ।" and "haan," are the same word: punctuation is stripped as its own character.
_PUNCTUATION = {ord(c): " " for c in ".,!?;:\"'`।॥…-–—()[]{}"}


@dataclass(frozen=True)
class SpokenItem:
    name: str
    quantity: int
    unit: str
    price_paise: int
    converted_pack: bool = False


def answer_numbers(text: str) -> list[float]:
    """All amounts in an answer, retaining decimals and compound number words."""
    tokens = _tokens(_norm(text))
    numbers = []
    index = 0
    while index < len(tokens):
        if index and tokens[index] in _PARTICLES and tokens[index - 1] in _PARTICLE_HEADS:
            index += 1
            continue
        found = _number_at(tokens, index)
        if not found:
            index += 1
            continue
        value, consumed = found
        index += consumed
        if (value in range(20, 100, 10) and tokens[index - 1].isascii()
                and tokens[index - 1].isalpha() and index < len(tokens)
                and tokens[index] in {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine"}):
            value += _WORDS[tokens[index]]
            index += 1
        numbers.append(value)
    return numbers


def parse_number(text: str) -> int | None:
    """The first number in a short answer, digits or words: "bees rupaye" -> 20."""
    tokens = _tokens(_norm(text))
    for index in range(len(tokens)):
        if tokens[index] in _PARTICLES and index > 0 and tokens[index - 1] in _PARTICLE_HEADS:
            continue  # "kar do" is a command, not two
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


# After a number these words make it money, not a count: "maggi 40 ka", "sabun 25 rupaye".
_PRICE_TAILS = _CURRENCY | {"ka", "ke", "ki", "का", "के", "की", "cha", "चा", "ची"}


def needs_smaller_unit(text: str, unit: str) -> bool:
    """An integer stock row cannot represent a part of a kilo or litre."""
    unit = unit.lower().strip()
    if unit in {"kg", "kilo", "kilogram"}:
        large, small = r"(?:kg|kilos?|kilograms?|किलो)", r"(?:g|grams?|gm|gms|ग्राम)"
    elif unit in {"litre", "liter", "l", "ltr"}:
        large, small = r"(?:l|litres?|liters?|ltr|लीटर|लिटर)", r"(?:ml|millilitres?|milliliters?|मिलीलीटर)"
    else:
        return False
    text = _norm(text)
    fraction = r"(?:half|quarter|aadha|adha|dedh|dhai|paav|आधा|अर्धा|डेढ़|पाव|\d*\.\d*[1-9]\d*|\d+/\d+)"
    return bool(re.search(
        rf"(?:^|[\s,])(?:{fraction}(?:\s+a)?\s*{large}|\d+\s*{small})(?=$|[\s,.;।!?])", text
    ))


def quantity_near(text: str, name: str, *, default: int = 0) -> int:
    """The count the owner put beside the goods, for a plan that sent one by default instead.

    "Fatima ko do maggi udhaar likh do": "do" is also a verb's particle, so a plan can read the
    sentence as "give maggi" and send quantity 1. A number standing immediately beside the product's
    name — "do maggi", "ek kilo maggi", "maggi char" — is that line's count, in whatever numerals
    the owner spoke. Anything else returns `default`, so the plan's own reading is kept.
    """
    tokens = _tokens(_norm(text))
    names = _tokens(_norm(name))
    if not tokens or not names:
        return default
    for index in range(len(tokens) - len(names) + 1):
        if tokens[index : index + len(names)] != names:
            continue
        return _count_beside(tokens, index, len(names)) or default
    return default


def _count_beside(tokens: list[str], index: int, length: int) -> int | None:
    for spot in (index - 1, index - 2):
        if spot < 0:
            continue
        between = tokens[spot + 1 : index]
        if any(word not in _UNITS for word in between):
            continue
        if tokens[spot] in _PARTICLES and spot > 0 and tokens[spot - 1] in _PARTICLE_HEADS:
            continue
        found = _number_at(tokens, spot)
        if found and found[1] == 1:
            return _as_count(found[0])
    after = index + length
    found = _number_at(tokens, after)
    if found and found[1] == 1 and (after + 1 >= len(tokens) or tokens[after + 1] not in _PRICE_TAILS):
        return _as_count(found[0])
    return None


def _as_count(value: float) -> int | None:
    """A count is a whole number a shop sells in one line; money and 0/1 are never a count here."""
    count = int(value)
    if count != value or count < 2 or count > 99:
        return None
    return count


def _price_paise(value: float) -> int:
    """Shop talk is in rupees; everything on the wire and in the database is integer paise."""
    return int(round(value * 100))


def parse_line(segment: str) -> SpokenItem | None:
    """One spoken line of stock into a name, quantity, unit and price. None when it is not one."""
    normalized = _norm(segment)
    # An explicit factor belongs only to this line. Boxes can differ between products.
    pack = re.fullmatch(
        r"\s*(\d+)\s+(?:box(?:es)?|cartons?)\s+(?:of\s+)?(.+?)\s+"
        r"(?:jisme|with|containing)\s+(\d+)\s+(packs?|packets?|bottles?|pieces?)\s+"
        r"(?:per|each)\s+(?:box|carton)(?:\s+hai)?(?:\s+(?:at\s+)?(\d+(?:\.\d{1,2})?)"
        r"\s*(?:rupees?|rupaye|rs)(?:\s+each)?)?\s*[.।]?\s*", normalized,
    )
    if pack:
        boxes, name, size, base, price = pack.groups()
        count = int(boxes) * int(size)
        if 0 < count <= 100_000:
            unit = {"pack": "packet", "packet": "packet", "bottle": "bottle", "piece": "pc"}[base.rstrip("s")]
            return SpokenItem(name.strip(), count, unit, _price_paise(float(price or 0)), converted_pack=True)
    tokens = _tokens(normalized)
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
    if not numbers_seen:
        # "namaste kaise ho" is not a stock line; only numbers make one.
        return None
    if not name and not price:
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


def ungroup_stock_amounts(text: str) -> str:
    """Keep 1,00,000 and 100,000 intact before splitting a spoken list at commas."""
    return re.sub(
        r"(?<!\d)\d{1,3}(?:(?:,\d{3})+|(?:,\d{2})+,\d{3})(?!\d)",
        lambda match: match[0].replace(",", ""), text,
    )


def parse_stock_lines(text: str) -> list[SpokenItem]:
    """Every stock line in one utterance. Empty when nothing parseable was said."""
    if not text or not text.strip():
        return []
    items: list[SpokenItem] = []
    for segment in _SPLIT.split(ungroup_stock_amounts(_norm(text))):
        item = parse_line(segment or "")
        if item is None:
            continue
        if not item.name and item.price_paise:
            # "do kilo chini, nabbe rupaye kilo": the price came after the comma, on its own. It
            # belongs to the line just said, not to nothing.
            if items and not items[-1].price_paise:
                items[-1] = replace(items[-1], price_paise=item.price_paise)
            continue
        if item.name or item.price_paise:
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
    "ji", "जी", "bhai", "भाई", "sir", "madam", "tara", "taara", "तारा", "there", "yaar", "यार",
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


def detect_closing(text: str) -> bool:
    """True when a short utterance is the owner wrapping up, so the assistant should go quiet.

    Naming the shop ("dukaan band kar do") is the counter's close of day, not the assistant nodding
    off, so a counter word vetoes it.
    """
    cleaned = " ".join(text.lower().split()).strip(" .!?।")
    if not cleaned:
        return False
    if any(word in cleaned for word in lexicon.phrases("counter")):
        return False
    return any(phrase in cleaned for phrase in lexicon.closing_phrases())


def closed_stock_request(text: str) -> tuple[str, int, str | None] | None:
    """A single closed-shop piece count with an optional explicit rupee price."""
    phrase = " ".join(text.lower().strip(" .!।॥").split())
    match = re.fullmatch(
        r"(?:(?:इन्वेंटरी में|इन्वेंट्री में|स्टॉक में|inventory mein) )?"
        r"(\d{1,5}) (?:पीस |pieces? |pcs? )?([^,;।]+?) (?:ऐड करो|ऐड कर दो|जोड़ो|जोड़ दो|add karo)",
        ungroup_stock_amounts(phrase),
    )
    if not match or int(match[1]) == 0:
        return None
    name = re.sub(r" (?:इन्वेंटरी में|इन्वेंट्री में|स्टॉक में|inventory mein)$", "", match[2])
    price = re.search(r" (₹\s*\d+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})? (?:रुपये|रुपए|rupees?))$", name)
    if price:
        name = name[:price.start()].strip()
    if not name or len(name) > 80 or len(name.split()) > 5 or answer_numbers(name) or "₹" in name:
        return None
    if set(name.split()) & {
        "और", "and", "aur", "को", "के", "का", "की", "में", "नहीं", "मत", "बिल", "खाते",
        "रुपये", "दाम", "रेट", "किलो", "लीटर", "kg", "litre", "से", "ऑर्डर", "सप्लायर",
    }:
        return None
    return name, int(match[1]), price[1] if price else None


def setup_count_target(text: str) -> str | None:
    phrase = " ".join(text.lower().translate(_PUNCTUATION).split())
    for pattern in (
        r"(?:सूची में |हमारे पास )?कितन[ेीा] (.+?) हैं?(?: सूची में| हमारे पास)?",
        r"(?:सूची में |हमारे पास )?(.+?) कितन[ेीा] हैं?(?: सूची में| हमारे पास)?",
        r"(.+?) (?:के|की) कितन[ेी] (?:पीस|पीसेस|पैकेट|बोतलें) हैं?",
        r"how many (.+?) (?:are there|do we have|are in stock)",
    ):
        match = re.fullmatch(pattern, phrase)
        if match and len(match[1]) <= 80:
            return match[1]
    return None


def setup_count_change(text: str) -> tuple[str, int] | None:
    """A named whole-stock correction, never a partial removal or a bare price."""
    phrase = " ".join(text.lower().strip(" .!।॥").split())
    for pattern in (
        r"(?:सारे |सभी |सब )?(.+?)(?: को)? (?:हटा दो|हटाओ|निकाल दो)",
        r"(.+?)(?: को| का स्टॉक| की मात्रा| की संख्या)? (?:शून्य|जीरो|ज़ीरो|0) (?:कर दो|करो|रखो)",
        r"(?:saare |sab )?(.+?)(?: ko)? (?:hata do|hatao|zero kar do)",
        r"(.+?)(?: को| का स्टॉक| की मात्रा| की संख्या)? ([a-z]+|\d{1,5}|[\u0900-\u097F]+) (?:पीस|पीसेस|पेइस|pieces?|pcs?) (?:कर दो|करो|रखो)",
        r"set (.+?)(?: stock)? to (\d{1,5})(?: pieces?)?",
        r"remove (?:all )?(.+)",
        r"set (.+?)(?: stock)? to (?:zero|0)",
    ):
        match = re.fullmatch(pattern, phrase)
        if match:
            name = match[1]
            if len(name) > 80 or answer_numbers(name) or set(name.split()) & {
                "और", "aur", "and", "नहीं", "मत", "not", "mat", "nahi",
            }:
                return None
            quantity = parse_number(match[2]) if match.lastindex == 2 else 0
            if quantity is None or not 0 <= quantity <= 99999:
                return None
            return name, quantity
    return None


def setup_control(text: str) -> str | None:
    """Recognize whole setup commands before stock parsing can turn दो into a quantity."""
    phrase = " ".join(text.lower().translate(_PUNCTUATION).split())
    phrase = phrase.removeprefix("कि ").removeprefix("ki ")
    if phrase in {
        "cancel", "cancel it", "cancel this", "cancel transaction", "cancel the transaction",
        "cancel this transaction", "cancel kar do", "cancel kar do isko", "isko cancel kar do",
        "transaction cancel kar do", "रद्द करो", "रद्द कर दो", "रद्द करा", "व्यवहार रद्द करा",
    } or re.fullmatch(
        r"(?:(?:इसको|इसे|ट्रांजैक्शन|ट्रांजेक्शन) )?(?:कैंसिल|कैंसल|कैनसिल|कॅन्सल|cancel)"
        r"(?: कर दो| करो| करा)?(?: इसको| इसे)?", phrase
    ):
        return "cancel"
    if phrase in {"ah", "uh", "hmm", "umm", "अह", "आह", "हम्म"}:
        return "unclear"
    if phrase in {
        "हाँ", "हां", "हा", "હા", "haan", "han", "ha", "yes", "हो", "हो जोडा त्याला",
        "जोडा", "जोडा त्याला", "जोड़ दो", "जोड दो", "जोड़ दो इन्हें", "जोड़ दीजिए",
        "जोड़ दो दोनों", "दोनों जोड़ दो", "हाँ जोड़ दो", "हां जोड़ दो", "jod do", "jodo",
        "haan jod do", "add them", "add both", "save them", "save it", "सेव कर दो",
    }:
        return "confirm"
    return None


def detect_confirmation(text: str) -> str | None:
    """`yes` / `no` for a turn that states agreement or refusal, wherever the word sits in it."""
    cleaned = " ".join(text.lower().split())
    if not cleaned:
        return None
    # Speech-to-text writes Hindi sentences with a danda ("हाँ।") and often a comma; strip punctuation
    # as separate characters so "हाँ।" still counts as the yes word "हाँ".
    words = set(cleaned.translate(_PUNCTUATION).split())
    if any(word in lexicon.reject_words() for word in words) or says(cleaned, ("नहीं करो", "नको")):
        return "no"
    if any(word in lexicon.confirm_words() for word in words) or says(cleaned, ("kar do", "हाँ जी")):
        return "yes"
    return None


def is_bare_yes(text: str) -> bool:
    """True when the whole turn is agreement and nothing else: "haan", "yes ji", "theek hai".

    `detect_confirmation` answers "did this turn agree", which is what a read-back needs — but
    "dukaan band kar do" also agrees ("kar do"), and it is a command with a job in it. This one
    answers "is there any other word in the sentence", so a bare yes can be told from a yes that
    carries new work.
    """
    words = [word for word in text.lower().translate(_PUNCTUATION).split() if word]
    if not words:
        return False
    allowed = set(lexicon.confirm_words()) | {
        "yes", "ye", "yeah", "yep", "ok", "okay", "please", "ji", "jee", "sahi", "sahi hai",
        "theek", "thik", "hai", "theek hai", "bilkul", "correct", "ha", "हाँ", "हां", "जी", "ठीक",
        "सही", "है", "बिल्कुल",
    }
    return all(word in allowed for word in words)


def read_turn(text: str) -> str | None:
    """What a short turn is on its own: `confirm`, `reject` or `close`; None when it is a command.

    This is the fallback reading for a provider that has no opinion (the offline mock) and the
    cross-check for one that does. It is deliberately narrow — a long sentence is never steered by it,
    because "nahi, do kilo dena" is a correction and only the planner can tell the difference.
    """
    cleaned = " ".join(text.lower().split())
    if not cleaned or len(cleaned.split()) > 5:
        return None
    if any(word in cleaned for word in lexicon.phrases("counter")):
        return None
    if detect_closing(cleaned):
        return "close"
    verdict = detect_confirmation(cleaned)
    return {"yes": "confirm", "no": "reject"}.get(verdict or "")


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


_SENTENCE = re.compile(r"[.।!?]+")


def already_said(tail: str, spoken: str) -> bool:
    """True when `tail` only rephrases a sentence `spoken` already carried.

    A plan often ends with a "say" step that repeats the write's own sentence ("dukaan band kar
    di gayi hai" right behind the close acknowledgement), so the owner heard the same thing twice.
    Compared on words, not phrases: any language, no word list.
    """
    words = [word for word in _tokens(_norm(tail)) if len(word) > 1]
    if not words:
        return True
    for sentence in _SENTENCE.split(spoken):
        bank = {word for word in _tokens(_norm(sentence)) if len(word) > 1}
        if bank and sum(1 for word in words if word in bank) / len(words) >= 0.7:
            return True
    return False


def merge_stock(model_items: list[dict], transcript: str) -> list[dict]:
    """Spoken values fill what the model left out, and lines the model missed are kept.

    The model decides which tool and which products; the transcript decides the numbers, because
    it is the only faithful record of what the owner said.
    """
    parsed = parse_stock_lines(transcript)
    merged: list[dict] = []
    matches: list[tuple[dict, object | None]] = []
    for item in model_items:
        line = dict(item)
        match = None
        for spoken_line in parsed:
            if _same_name(line.get("name", ""), spoken_line.name):
                match = spoken_line
                quantity = int(line.get("quantity") or 0)
                if spoken_line.converted_pack:
                    line["quantity"], line["unit"] = spoken_line.quantity, spoken_line.unit
                    line["name"] = spoken_line.name
                elif not quantity:
                    line["quantity"] = spoken_line.quantity
                if not line.get("price_paise"):
                    line["price_paise"] = spoken_line.price_paise
                elif spoken_line.price_paise:
                    # The words carry the number; a model that heard "pachanve" as 55 may not
                    # overrule the token the transcript actually holds.
                    line["price_paise"] = spoken_line.price_paise
                # A generic count yields to the unit the owner said: "paanch peti" is five boxes of
                # bottles, not five packets. A count already converted to its base amount (120 pc
                # for "das dozen") is left alone.
                generic = (line.get("unit") or "pc").strip().lower() in ("pc", "packet")
                if generic and spoken_line.unit not in ("pc", "packet"):
                    if not quantity or quantity == spoken_line.quantity:
                        line["unit"] = spoken_line.unit
                break
        merged.append(line)
        matches.append((line, match))
    for spoken_line in parsed:
        if not any(_same_name(line.get("name", ""), spoken_line.name) for line in merged):
            merged.append(
                {"name": spoken_line.name, "quantity": spoken_line.quantity,
                 "unit": spoken_line.unit, "price_paise": spoken_line.price_paise}
            )
    # One spoken price belongs to the line it was said after. When the model spread it over several
    # lines and the transcript names fewer prices, the unpriced lines are asked, not guessed at.
    priced_parsed = [spoken_line for spoken_line in parsed if spoken_line.price_paise]
    if priced_parsed and sum(1 for line, _ in matches if line.get("price_paise")) > len(priced_parsed):
        for line, match in matches:
            if match is not None and not match.price_paise:
                line["price_paise"] = 0
    return merged


# ---- Shared words: ordinals and pack sizes --------------------------------------------------
# Both the parked-answer path and the setup draft resolve "doosra" here, so one sentence means the
# same thing whichever question is open.

ORDINALS: dict[str, int] = lexicon.ordinals()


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


# Devanagari consonants in Latin letters. A name is compared on the letters that survive both the
# script it is written in and the vowels each spelling adds: "शर्मा जी" and "Sharma Distributors"
# share "shrm", so the owner naming one is naming the other. The table is letters, not words.
_DEVA_LETTERS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "k", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f",
    "ं": "n", "ँ": "n", "ः": "h",
}
_VOWELS = set("aeiou")


def name_key(text: str) -> str:
    """A name on the letters that survive spelling and script: "शर्मा" and "Sharma" are both "shrm".

    Vowel signs are dropped, because each spelling of a spoken name writes its vowels differently,
    and Latin vowels are dropped for the same reason. Two names with the same key are the same name
    said in two scripts; the caller still refuses to guess when more than one name shares a key.
    """
    latin = []
    for char in (text or "").lower():
        if char in _DEVA_LETTERS:
            latin.append(_DEVA_LETTERS[char])
        elif "a" <= char <= "z":
            latin.append(char)
        elif char.isdigit():
            latin.append(char)
        elif char.isspace():
            latin.append(" ")
        # A vowel sign, a virama or anything else says nothing about the name's letters.
    words = ["".join(c for c in word if c not in _VOWELS) for word in "".join(latin).split()]
    return " ".join(word for word in words if word)
