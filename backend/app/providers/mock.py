"""Mock providers: deterministic, offline, no keys. This is the default and the test path."""

import json
import re

from pydantic import ValidationError

from app import lexicon, messages, spoken
from app.providers.base import (
    HistoryTurn,
    InferenceProvider,
    Plan,
    SceneRead,
    ToolDoc,
    Transcript,
)
from app.schemas import Language
from app.services import setup as setup_service
from app.services.errors import ProviderError

NUMBER_WORDS: dict[str, int] = {
    "ek": 1, "one": 1, "एक": 1,
    "do": 2, "two": 2, "दो": 2, "दोन": 2,
    "teen": 3, "three": 3, "tin": 3, "तीन": 3,
    "char": 4, "four": 4, "चार": 4,
    "paanch": 5, "panch": 5, "five": 5, "पांच": 5, "पाच": 5,
    "chhah": 6, "che": 6, "six": 6, "छह": 6, "सहा": 6,
    "saat": 7, "seven": 7, "सात": 7,
    "aath": 8, "eight": 8, "आठ": 8,
    "nau": 9, "nine": 9, "नौ": 9, "नऊ": 9,
    "das": 10, "ten": 10, "दस": 10, "दहा": 10,
    "gyarah": 11, "eleven": 11, "ग्यारह": 11, "अकरा": 11,
    "barah": 12, "twelve": 12, "बारह": 12, "बारा": 12,
}

SALE_WORDS = (
    "bech", "becha", "bechi", "bech diya", "bech do", "bechli", "sold", "sale", "sold out",
    "बेच", "बेचा", "बेची", "बेच दिया", "बिक्री", "विकले", "विकली", "विकला", "विकल्या", "विक्री", "bikri", "vikle", "vikli",
)
SCAN_SHELF_WORDS = (
    "shelf", "shelf dikhao", "scan shelf", "scan catalog", "camera se dekho", "photo lo",
    "शेल्फ", "शेल्फ दिखाओ", "कैमरा से देखो", "फोटो लो", "शेल्फ दाखवा",
)
CHECK_CASH_WORDS = (
    "note gino", "cash gino", "paisa gino", "notes dekho", "cash dekho",
    "नोट गिनो", "नोट देखो", "कैश गिनो", "पैसे गिनो", "नोटा मोजा",
)
SCAN_CARD_WORDS = (
    "card dikhao", "card dikhata", "card dikha", "card padho", "scan card", "visiting card",
    "कार्ड दिखाओ", "कार्ड दिखाता", "कार्ड पढ़ो", "कार्ड दाखवा", "कार्ड वाच", "कार्ड",
)
SHOP_WORDS = (
    "shop", "dukan", "dukaan", "hisaab", "hisab", "report", "summary", "kaise chal",
    "kitni sale", "aaj", "today", "how was",
    "दुकान", "हिसाब", "हिशोब", "जानकारी", "बिक्री कितनी", "दुकान कैसी", "आज का", "आजचा", "आजची", "एकूण", "किती विक्री",
)
PAYMENT_WORDS = (
    "payment", "paid", "jama", "diye", "diye hain", "diya", "कर दिया", "चुका दिया",
    "भुगतान", "दिया", "दिये", "दिए", "जमा", "फेडले", "भरले", "चुकवल",
)
OUTSTANDING_WORDS = (
    "udhaar", "udhar", "udhari", "outstanding", "owes", "बाकीचे",
    "उधार", "उधारी", "थकबाकी",
)
STOCK_WORDS = (
    "stock", "bacha", "bachi", "left", "shelf", "स्टॉक", "साठा", "शिल्लक", "बचा", "बची", "बाकी",
)
STOCK_ADD_WORDS = (
    "aaya", "aayi", "aaye", "mila", "mili", "received", "delivery", "add karo",
    "आया", "आयी", "आए", "मिळाला", "मिळाले", "जोड़ो", "मिला",
)
PRICE_WORDS = (
    "price", "rate", "kitne ka", "kitne ki", "how much for", "कीमत", "दाम", "भाव", "किंमत", "कितने का", "किती रुपये",
)
QUESTION_WORDS = (
    "kitna", "kitni", "kitne", "kya", "how", "much", "many", "left", "bacha", "bachi", "batao", "tell",
    "कितना", "कितनी", "कितने", "क्या", "किती", "बताओ", "बचा", "बची", "शिल्लक", "सांगा",
)
UNIT_WORDS = (
    "kilo", "kilos", "kg", "packet", "packets", "piece", "pieces", "packs", "bottle", "bottles", "nag", "litre",
    "litres", "ltr", "gram", "grams", "bori",
    "किलो", "पैकेट", "नग", "बोरी", "लीटर", "पुडी", "ग्राम",
)
STOP_WORDS = set(SALE_WORDS) | set(UNIT_WORDS) | set(NUMBER_WORDS) | {
    "me", "ne", "ko", "kar", "diya", "de", "do", "ki", "ka", "hai", "tha", "the", "aur", "bhi",
    "sale", "karo", "karna", "likh", "likho", "entry", "add", "record", "aaj", "ke", "liye",
    "मैं", "ने", "को", "कर", "दिया", "दे", "दो", "की", "का", "है", "था", "और", "भी", "बिक्री",
    "करो", "करना", "लिखो", "एंट्री", "जोड़ो", "बेचा", "हुआ", "गया", "of", "the", "a",
    "मी", "ला", "ची", "चा", "चे", "मध्ये", "करा", "नोंद", "टाका", "लिहा", "सांगा", "म्हणा",
    "आहे", "झाले", "झाली", "झाला", "हो", "बरं", "कृपया", "च", "आणि", "पण",
    "on", "for", "of", "credit", "cash", "upi", "udhaar", "udhar", "online",
    "di", "de", "दी", "दे", "बेचे", "बेची", "beche", "becha",
    "नकद", "कैश", "रोख", "उधार", "उधारी", "यूपीआई", "ऑनलाइन", "udhari",
    # Whisper's frequent spellings of "is"/"what" when Indic audio is transcribed imperfectly.
    "अहे", "आहे", "काय", "का", "काही", "बेचती", "bechti", "vikla", "विकलं",
} | set(PAYMENT_WORDS) | set(OUTSTANDING_WORDS) | set(STOCK_WORDS) | set(STOCK_ADD_WORDS) | set(PRICE_WORDS) | set(QUESTION_WORDS) | {
    "payment", "jama", "जमा", "paid", "diye", "दिया", "दिये", "दिए", "stock", "स्टॉक", "साठा",
    "price", "rate", "कीमत", "दाम", "भाव", "किंमत", "kya", "what", "is", "batao", "tell", "much",
    "बाकी", "baaki", "udhaar", "udhar", "उधार", "उधारी", "kitna", "kitni", "kitne", "कितना", "किती",
    "rupaye", "rupees", "रुपये", "kije", "किए", "केले", "केली", "kya", "kay", "काय",
    "kiye", "kiya", "kijiye", "किया",
}

ORDER_WORDS = ("order", "ऑर्डर", "ऑर्डर", "ऑर्डर")
DELIVERY_WORDS = (
    "de diya", "de diye", "de di", "deliver", "delivered", "pahuncha", "pahunch gaya", "पहुंचा",
    "पोहोच", "दे दिया", "दिली", "दिले", "पोहोचव", "दे दीजिए",
)
ORDER_STATUS_WORDS = (
    "kaunse", "kitne", "status", "baki", "pending", "बाकी", "कितने", "कौनसे", "स्टेटस", "किती", "कुठल्या",
)
SUPPLIER_WORDS = ("supplier", "सप्लायर", "व्यापारी", "होलसेलर", "wholesaler", "distributor")
EXPIRY_WORDS = (
    "expiry", "expire", "expiring", "kharab", "kharab hone", "पुराना", "एक्सपायरी", "एक्सपायरी",
    "खराब", "कालबाह्य", "ताजेपणा", "एक्सपायर",
)
REORDER_WORDS = (
    "reorder", "mangana", "mangau", "mangwana", "mangaana", "kharidna", "मंगाना", "मागव", "खरेदी",
    "मंगवाना", "मँगवाना",
)
PRICE_CHANGE_WORDS = (
    "badal", "badlo", "badla", "badal do", "change", "karo rate", "rate kar do", "kar do", "बदल",
    "बदला", "बदलो", "बदल दो", "कर दो", "करा", "करून टाक",
)
SUPPLIER_PAY_WORDS = (
    "diya", "diye", "de diye", "de do", "paid", "pay", "chuka", "chukaya", "payment",
    "दिया", "दिए", "दिले", "दिला", "दिली", "दे दो", "पेमेंट", "चुका", "चुकाया", "पैसे दिए",
)
ADD_PRODUCT_WORDS = (
    "naya maal", "naya product", "new product", "naya saman", "add product", "list me jodo",
    "नया सामान", "नया प्रोडक्ट", "नवीन वस्तू", "यादीत जोड",
)
ORDER_STOP = set(ORDER_WORDS) | {
    "ka", "ke", "ki", "ko", "ji", "hai", "hain", "batao", "सांगा", "का", "के", "की", "को", "है", "हैं",
    "चा", "ची", "चे", "ला", "आहे", "आहेत", "aaj", "आज",
}
SUPPLIER_STOP = set(SUPPLIER_WORDS) | set(PAYMENT_WORDS) | {
    "ko", "se", "ne", "ka", "ke", "ki", "rupees", "rupaye", "रुपये", "को", "ला", "दिले", "दिया",
}
PRICE_CHANGE_STOP = set(PRICE_CHANGE_WORDS) | set(PRICE_WORDS) | ORDER_STOP | {
    "price", "rate", "ka", "ki", "ko", "kar", "do", "rupaye", "rupees", "per", "प्रति",
}
ADD_PRODUCT_STOP = set(ADD_PRODUCT_WORDS) | set(PRICE_WORDS) | {
    "naya", "nayi", "new", "jodo", "jod", "add", "product", "samaan", "saman", "maal", "me", "mera",
    "price", "rate", "stock", "rupaye", "rupees", "ka", "ke", "ki", "list", "की", "के", "का", "रुपये",
    "स्टॉक", "साठा", "जोड़ो", "जोड", "नया", "वस्तू", "प्रोडक्ट", "यादीत",
}

# Phrase-level words for the per-mode tools. Each list covers Hinglish, Devanagari Hindi and
# Marathi, because the owner may switch language mid-conversation.
YES_WORDS = ("haan", "han", "ha", "yes", "ji haan", "theek hai", "ok", "okay", "sahi", "kar do",
             "हाँ", "हां", "जी", "ठीक", "हो", "कर दो", "होय", "बरं", "करा")
NO_WORDS = ("nahi", "nahin", "na", "no", "mat", "mat karo", "chhodo", "cancel", "नहीं", "ना", "मत",
            "छोड़ो", "रहने दो", "नको", "थांब")
CANCEL_WORDS = ("cancel", "radd", "chhodo", "band karo", "रद्द", "छोड़ो", "बंद करो", "रद्द करा", "थांब")
TOTAL_WORDS = ("total", "kitna hua", "kitne ka hua", "kittna", "bill", "sab mila ke",
               "टोटल", "कुल", "कितना हुआ", "किती झाले", "बिल", "एकूण")
PAY_WORDS = ("payment", "cash", "upi", "online", "paid", "paisa de", "paisa diya", "le lo",
             "नकद", "कैश", "रोख", "भुगतान", "दे दो", "घे", "घ्या")
REMOVE_WORDS = ("hata", "hatao", "remove", "nikal", "nikalo", "minus", "कम", "हटा", "हटाओ", "निकाल",
                "काढ", "काढा")
CREDIT_ADD_WORDS = ("udhaar", "udhar", "credit", "likh", "likho", "chadha", "baaki", "उधार", "उधारी",
                    "चढ़ा", "लिख", "लिखो", "बाकी", "थकबाकी", "येणे")
NEW_CUSTOMER_WORDS = ("naya customer", "nayi customer", "new customer", "naya grahak", "customer jodo",
                      "नया ग्राहक", "नया कस्टमर", "नवीन ग्राहक", "ग्राहक जोड")
ALIAS_WORDS = ("alias", "naam", "doosra naam", "dusra naam", "bole", "bolte hain", "kehte hain",
               "नाम", "दूसरा नाम", "कहते हैं", "बोलते हैं", "नाव", "असे म्हणतात")
LINK_WORDS = ("supplier se", "supplier ka", "jodo", "link", "jod do", "सप्लायर का", "जोड़ो", "जोड",
              "जोड़ दो", "मिला", "जोडा")
SUPPLIER_ADD_WORDS = ("naya supplier", "new supplier", "supplier jodo", "supplier add",
                      "नया सप्लायर", "नवीन सप्लायर", "सप्लायर जोड़ो", "सप्लायर जोड")
UPDATE_WORDS = ("update", "badlo", "badal", "sahi karo", "theek karo", "बदलो", "बदल", "ठीक करो",
                "अपडेट", "सुधार", "बदला")
SEND_WORDS = ("send", "bhej", "bhejo", "bhej do", "order bhej", "भेज", "भेजो", "भेज दो", "पाठव",
              "पाठवा", "पाठवा द्या")
HELP_WORDS = ("help", "madad", "kya kar sakti", "kya kar sakte", "kya kya kar", "options",
              "मदद", "क्या कर सकती", "क्या कर सकते", "मदत", "काय करू")
BACK_WORDS = ("bas", "bas itna", "waps", "wapas", "idle", "kuch nahi", "chhodo",
              "बस", "वापस", "कुछ नहीं", "छोड़ो", "पुरे", "पुरं")
BRIEF_WORDS = ("brief", "briefing", "subah", "morning", "aaj ka hisaab", "aaj ka summary", "report",
               "how was today", "how was the day", "aaj kaisa", "din kaisa", "business kaisa",
               "सुबह", "आज का हिसाब", "रिपोर्ट", "सकाळ", "आजचा हिशोब", "अहवाल")
INBOX_WORDS = ("inbox", "sujhav", "sujhaw", "suggestion", "recommendation", "pending",
               "सुझाव", "सूचना", "सल्ला", "बाकी", "प्रस्ताव")
KHATA_WORDS = ("khata", "khaata", "khate", "खाता", "खाते", "खातं")
SUPPLIER_DUES_WORDS = ("dues", "due", "baki", "baaki", "dena hai", "kitna dena", "बाकी", "देना है",
                       "कितना देना", "बाकी आहे", "देणे")
SUPPLIER_ORDER_WORDS = ("supplier ko order", "order karna", "order karo", "mangana", "mangau",
                        "mangwana", "kharidna", "सप्लायर को ऑर्डर", "ऑर्डर करो", "मंगाना", "मागव",
                        "मागवा", "खरेदी")
CATALOG_WORDS = ("catalog", "catalogue", "samaan", "product list", "कैटलॉग", "सामान", "प्रोडक्ट",
                 "वस्तू", "यादी")

WORD_RE = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)


def _phrase_without(tokens: list[str], drop: set[str]) -> str:
    kept = [
        token
        for token in tokens
        if token not in drop and token not in STOP_WORDS and not token.isdigit()
    ]
    return " ".join(kept).strip()


def _order_parts(text: str) -> tuple[str, str]:
    for marker in ("ke liye", "के लिए", "साठी", "च्या साठी"):
        if marker in text:
            customer, rest = text.split(marker, 1)
            return customer.strip(), rest
    # English puts the customer last: "five kilos of rice for Sharma ji".
    for marker in (" for ", " to "):
        if marker in text:
            rest, customer = text.split(marker, 1)
            return customer.strip(), rest
    return "", text


def _stock_number(tokens: list[str]) -> int:
    for index, token in enumerate(tokens):
        if token in ("stock", "स्टॉक", "साठा") and index + 1 < len(tokens):
            following = tokens[index + 1]
            if following.isdigit():
                return int(following)
            if following in NUMBER_WORDS:
                return NUMBER_WORDS[following]
    return 0


def _tokens(text: str) -> list[str]:
    return [match.group(0).lower() for match in WORD_RE.finditer(text.replace("₹", " rupaye "))]


RUPEES_WORDS = {"rupaye", "rupees", "rupay", "rs", "rupiya", "रुपये", "रुपया", "रुपय", "रु"}
SETUP_SPLIT = re.compile(r"[,;\n।]|\band\b|\baur\b|और", re.IGNORECASE)
SETUP_STOP = set(STOP_WORDS) | set(UNIT_WORDS) | {
    "bas", "ready", "shuru", "start", "chalu", "ho", "gaya", "jodo", "jod", "add", "dal",
    "saman", "maal", "stock", "list", "me", "mera", "hai", "hain", "rakha", "rakhi", "pade", "padi",
    "बस", "तैयार", "शुरू", "सुरु", "चालू", "जोड़ो", "जोड", "सामान", "माल", "स्टॉक", "साठा",
    "यादीत", "में", "मेरा", "है", "हैं", "रखा", "रखी", "पड़ा", "पड़ी", "झाले", "पुरे",
}
SETUP_ASK_WORDS = (
    "kya karna", "kya karu", "kya kare", "kahan se", "kya karna hai", "setup", "kaise shuru",
    "क्या करना", "क्या करूँ", "क्या करू", "कहाँ से", "कसा सुरू", "काय करायचं", "काय करू",
    "what should", "what next", "what do i do", "how do i start",
)


def _setup_price_and_qty(tokens: list[str]) -> tuple[int, int]:
    """(price_paise, quantity) from one spoken item: 'cheeni 20 kilo 44 rupaye'."""
    price = 0
    price_index = -1
    for index, token in enumerate(tokens):
        if token in RUPEES_WORDS and index > 0:
            for back in range(index - 1, -1, -1):
                candidate = tokens[back]
                if candidate.isdigit() and 0 < int(candidate) <= 100_000:
                    price, price_index = int(candidate) * 100, back
                    break
                if candidate in NUMBER_WORDS:
                    price, price_index = NUMBER_WORDS[candidate] * 100, back
                    break
            break
    quantity = 0
    for index, token in enumerate(tokens):
        if index == price_index:
            continue
        value = None
        if token.isdigit() and 0 < int(token) <= 100_000:
            value = int(token)
        elif token in NUMBER_WORDS:
            value = NUMBER_WORDS[token]
        if value is not None:
            following = tokens[index + 1] if index + 1 < len(tokens) else ""
            if following in UNIT_WORDS or following in {"ka", "ki", "के", "का", "की"}:
                return price, value
            if quantity == 0:
                quantity = value
    return price, quantity


def _plan_setup(text: str, tokens: list[str], language: Language, state: dict) -> Plan | None:
    """The offline stand-in for a model-driven setup conversation (used by tests and mock mode)."""
    small = spoken.detect_small_talk(text)
    if small:
        step = str(state.get("next_step") or "")
        if not step:
            # The script's own next line, so a greeting still moves the shop forward.
            step = messages.setup_needs_stock(language) if int(state.get("items_count") or 0) == 0 else messages.setup_ask_more(language)
        return Plan(reply=messages.small_talk(small, language, step), reading="greeting")
    shelf = int(state.get("items_count") or 0) + int(state.get("queued") or 0)
    done_tokens = {token.strip(",.!?।;:") for token in text.split()}
    if shelf > 0 and (setup_service.detect_finish(text) or done_tokens & lexicon.done_phrases()):
        return Plan(tool="setup_finish", arguments={}, reading="command")

    if any(word in text for word in SETUP_ASK_WORDS) and not any(token.isdigit() for token in tokens):
        return Plan(tool="setup_status", arguments={})

    items: list[dict] = []
    missing_price: list[str] = []
    for chunk in SETUP_SPLIT.split(text):
        chunk_tokens = _tokens(chunk)
        if not chunk_tokens:
            continue
        name = _phrase_without(chunk_tokens, SETUP_STOP)
        if not name or not any(token.isdigit() or token in NUMBER_WORDS for token in chunk_tokens):
            continue
        price, quantity = _setup_price_and_qty(chunk_tokens)
        unit = next((token for token in chunk_tokens if token in UNIT_WORDS), "")
        if not price:
            missing_price.append(_namecase(name))
            continue
        items.append({"name": _namecase(name), "quantity": quantity, "unit": unit or "pc", "price_paise": price})

    if items:
        return Plan(tool="setup_add_stock", arguments={"items": items})
    if missing_price:
        return Plan(reply=messages.setup_needs_price(product=missing_price[0], language=language))
    if int(state.get("items_count") or 0) == 0:
        return Plan(reply=messages.setup_needs_stock(language))
    return Plan(reply=messages.setup_ask_more(language))


def _quantity(tokens: list[str]) -> int:
    # `isdigit` and `int` both accept Devanagari numerals (२), which Whisper often returns.
    for token in tokens:
        if token.isdigit() and 0 < int(token) <= 999:
            return int(token)
    for token in tokens:
        if token in NUMBER_WORDS:
            return NUMBER_WORDS[token]
    return 1


def _product_phrase(tokens: list[str]) -> str:
    dropped = set(ORDER_WORDS) | set(ORDER_STATUS_WORDS) | {
        "ka", "ke", "ki", "karo", "kar", "do", "batao", "bhi", "jod", "jodo", "aur",
        "naya", "nayi", "new", "maal", "samaan", "saman", "product", "stock", "add",
        "भी", "जोड", "जोड़ो", "और", "पण", "आणि", "नया", "नवीन", "माल", "सामान", "साठा",
    }
    kept = [token for token in tokens if token not in STOP_WORDS and token not in dropped and not token.isdigit()]
    return " ".join(kept).strip()


SALE_LINE_SPLIT = re.compile(r"[,;\n।]|\s+(?:aur|and|ani|आणि|और)\s+", re.IGNORECASE)


def _sale_lines(text: str, tokens: list[str]) -> list[dict]:
    """Every item named in one breath: "do kilo cheeni aur ek sabun, cash" is two lines."""
    lines = []
    for chunk in SALE_LINE_SPLIT.split(text):
        part = _tokens(chunk)
        phrase = _product_phrase(part)
        if phrase:
            lines.append({"product_name": phrase, "quantity": _quantity(part)})
    return lines


def _namecase(name: str) -> str:
    """Keep a spoken name readable: capitalise each word, leave Devanagari untouched."""
    words = []
    for word in name.split():
        words.append(word[:1].upper() + word[1:] if word[:1].isascii() and word[:1].isalpha() else word)
    return " ".join(words)


def _amount_paise(tokens: list[str], limit: int = 100_000) -> int:
    """The rupee amount in a payment sentence, converted to paise. Digits win over number words.

    The default limit keeps a stock count ("cheeni 20") from reading as money; a sentence that
    names rupees passes a higher limit and lets the service cap the amount against the bill.
    """
    for token in tokens:
        if token.isdigit() and 0 < int(token) <= limit:
            return int(token) * 100
    for token in tokens:
        if token in NUMBER_WORDS:
            return NUMBER_WORDS[token] * 100
    return 0


def _paid_in_hand(text: str) -> bool:
    """Cash or UPI said out loud: money that is not owed, so a bill with no verb is still a sale."""
    return spoken.says(
        text,
        ("upi", "gpay", "online", "phonepe", "फोनपे", "यूपीआई", "cash", "nakad", "नकद", "कैश", "रोख"),
    )


def _names_quantity(tokens: list[str]) -> bool:
    return any(token.isdigit() or token in NUMBER_WORDS for token in tokens)


def _payment_said(text: str) -> bool:
    """Whether the owner named how they are paying, so the sale can go straight to the read-back."""
    return spoken.says(
        text,
        ("udhaar", "udhar", "udhari", "credit", "उधार", "उधारी", "उसनं", "upi", "gpay", "online",
         "phonepe", "फोनपे", "यूपीआई", "cash", "nakad", "नकद", "कैश", "रोख"),
    )


def _payment_mode(text: str) -> str:
    lowered = text.lower()
    if any(word in lowered for word in ("udhaar", "udhar", "credit", "उधार", "उधारी", "उसनं")):
        return "credit"
    if any(word in lowered for word in ("upi", "gpay", "online", "phonepe", "फोनपे", "यूपीआई")):
        return "upi"
    return "cash"


class MockReasoningProvider:
    """Keyword intent parser. Deterministic by design: same transcript, same plan, always.

    Its spoken replies come from `app.messages`, so mock mode is as trilingual as live mode: a
    Marathi session hears Marathi, an English one hears English. It is the offline default, the
    test path, and the baseline the transcript eval set measures.
    """

    name = "mock"

    def plan(
        self,
        *,
        transcript: str,
        language: Language,
        tools: list[ToolDoc],
        shop_context: dict,
        history: list[HistoryTurn],
        active_skills: list[str] | None = None,
    ) -> Plan:
        text = transcript.strip().lower()
        if not text:
            return Plan(reply=messages.empty_transcript(language))

        tokens = _tokens(text)

        if shop_context.get("setup") and shop_context["setup"].get("status") != "ready":
            plan = _plan_setup(text, tokens, language, shop_context["setup"])
            if plan is not None:
                return plan

        mode = str(shop_context.get("mode") or "IDLE").upper()

        # A bare "haan"/"nahi"/"bas" is a reading of the turn, not a tool call. The orchestrator acts
        # on `reading`; this is the offline stand-in for the live model's own judgement.
        reading = spoken.read_turn(text)
        if reading == "confirm":
            return Plan(reply=messages.listening_again(language), reading="confirm")
        if reading is not None:
            return Plan(reply=messages.going_quiet(language), reading="close" if reading == "close" else "reject")

        handlers = {
            "SALE": _sale_plan,
            "KHATA": _khata_plan,
            "STOCK": _stock_plan,
            "CATALOG": _catalog_plan,
            "SUPPLIERS": _suppliers_plan,
            "SUPPLIER_ORDER": _order_plan,
            "INBOX": _inbox_plan,
        }
        handler = handlers.get(mode)
        if handler is not None:
            plan = handler(text, tokens, language)
            return plan or Plan(reply=messages.unclear_intent(language))

        if any(word in text for word in HELP_WORDS):
            return Plan(tool="help", arguments={})
        if any(word in text for word in BACK_WORDS):
            return Plan(tool="back_to_idle", arguments={})
        if any(word in text for word in BRIEF_WORDS):
            return Plan(tool="morning_brief", arguments={})
        if any(word in text for word in INBOX_WORDS):
            return Plan(tool="open_inbox", arguments={})
        sale_items = _sale_lines(text, tokens)
        # "do kilo cheeni, cash": a quantity, the items and how they pay, with no verb at all.
        if _paid_in_hand(text) and sale_items and _names_quantity(tokens):
            return Plan(tool="start_sale", arguments={"items": sale_items, "payment_mode": _payment_mode(text)})
        # A settlement is work, not a door: the sentence names a customer and an amount, so the
        # offline stand-in records it exactly as the live model does, without opening a mode first.
        if any(word in text for word in PAYMENT_WORDS) and _amount_paise(tokens) and _product_phrase(tokens):
            return Plan(
                tool="record_payment",
                arguments={"customer_name": _product_phrase(tokens), "amount_paise": _amount_paise(tokens)},
            )
        if any(word in text for word in KHATA_WORDS) or any(word in text for word in OUTSTANDING_WORDS):
            return Plan(tool="open_khata", arguments={})
        if any(word in text for word in PAYMENT_WORDS) and any(token.isdigit() for token in tokens):
            return Plan(tool="open_khata", arguments={})
        if any(word in text for word in SUPPLIER_ORDER_WORDS) or any(word in text for word in REORDER_WORDS):
            return Plan(tool="order_from_supplier", arguments={})
        if any(word in text for word in SALE_WORDS):
            arguments: dict = {"items": sale_items}
            if _payment_said(text):
                arguments["payment_mode"] = _payment_mode(text)
            return Plan(tool="start_sale", arguments=arguments)
        if any(word in text for word in SUPPLIER_WORDS):
            if any(word in text for word in SCAN_CARD_WORDS):
                return Plan(tool="scan_supplier", arguments={})
            return Plan(tool="go_suppliers", arguments={})
        if any(word in text for word in ADD_PRODUCT_WORDS) or (
            any(word in text for word in PRICE_CHANGE_WORDS) and _amount_paise(tokens)
        ):
            return Plan(tool="go_catalog", arguments={})
        if any(word in text for word in STOCK_ADD_WORDS):
            return Plan(tool="go_stock", arguments={})
        if any(word in text for word in STOCK_WORDS):
            phrase = _product_phrase(tokens)
            if phrase:
                return Plan(tool="check_stock", arguments={"product_name": phrase})
            return Plan(tool="go_stock", arguments={})
        if any(word in text for word in PRICE_WORDS):
            phrase = _product_phrase(tokens)
            if phrase:
                return Plan(tool="ask_price", arguments={"product_name": phrase})
        if any(word in text for word in SHOP_WORDS) or text.endswith("?"):
            return Plan(tool="get_shop_info", arguments={})
        if any(word in text for word in CATALOG_WORDS):
            return Plan(tool="go_catalog", arguments={})

        return Plan(reply=messages.unclear_intent(language))


class MockSpeechProvider:
    """No audio decoding offline: the client's typed text is the transcript in mock mode."""

    name = "mock"

    def transcribe(self, *, audio: bytes, filename: str, language: Language) -> Transcript:
        return Transcript(text="", language=None)


class MockInferenceProvider(InferenceProvider):
    """Offline invoice reader: it accepts a JSON invoice file instead of a photo.

    Mock mode has no vision model, so a fake "photo" must carry its own invoice JSON. This keeps the
    whole scan → read-back → confirm → purchase path testable with no API key, and says so plainly
    instead of pretending to read a real photo.
    """

    name = "mock"

    def read_scene(
        self,
        *,
        image: bytes,
        mime_type: str,
        question: str,
        hints: list[str],
        language: Language,
    ) -> SceneRead:
        """No vision model offline, so a camera frame is described only from the detector labels.

        MediaPipe runs on the phone, so in mock mode the on-device labels are all the "seeing" there
        is; saying so out loud beats pretending a model looked at the photo.
        """
        if not hints:
            raise ProviderError(
                "Mock mode cannot see the camera. Set INFERENCE_PROVIDER=azure (or cerebras) to read photos."
            )
        return SceneRead(
            kind="other",
            summary=f"The phone detector is pointing at: {', '.join(hints[:4])}.",
            items=list(hints[:8]),
        )


def _sale_plan(text: str, tokens: list[str], language: Language) -> Plan | None:
    if any(word in text for word in CHECK_CASH_WORDS):
        return Plan(tool="check_cash", arguments={})
    if any(word in text for word in CANCEL_WORDS):
        return Plan(tool="cancel_sale", arguments={})
    if any(word in text for word in TOTAL_WORDS):
        return Plan(tool="read_total", arguments={})
    if any(word in text for word in PAY_WORDS):
        return Plan(
            tool="take_payment",
            arguments={"payment_mode": _payment_mode(text)},
        )
    if any(word in text for word in REMOVE_WORDS):
        phrase = _product_phrase(tokens)
        if phrase:
            return Plan(tool="remove_item", arguments={"product_name": phrase})
    phrase = _product_phrase(tokens)
    if phrase:
        return Plan(tool="add_item", arguments={"product_name": phrase, "quantity": _quantity(tokens)})
    return None


def _khata_plan(text: str, tokens: list[str], language: Language) -> Plan | None:
    phrase = _product_phrase(tokens)
    if any(word in text for word in PAYMENT_WORDS) and _amount_paise(tokens):
        if phrase:
            return Plan(
                tool="record_payment", arguments={"customer_name": phrase, "amount_paise": _amount_paise(tokens)}
            )
        return Plan(reply=messages.credit_needs_customer(language))
    if any(word in text for word in CREDIT_ADD_WORDS) and _amount_paise(tokens) and phrase:
        return Plan(
            tool="add_credit", arguments={"customer_name": phrase, "amount_paise": _amount_paise(tokens)}
        )
    if any(word in text for word in NEW_CUSTOMER_WORDS) and phrase:
        return Plan(tool="add_customer", arguments={"customer_name": phrase})
    if any(word in text for word in OUTSTANDING_WORDS):
        return Plan(tool="read_balance", arguments={"customer_name": phrase or None})
    return None


def _stock_plan(text: str, tokens: list[str], language: Language) -> Plan | None:
    phrase = _product_phrase(tokens)
    if spoken.says(text, EXPIRY_WORDS):
        return Plan(tool="expiry_check", arguments={})
    if not phrase:
        return None
    quantity = _quantity(tokens)
    if any(word in text for word in QUESTION_WORDS):
        return Plan(tool="check_stock", arguments={"product_name": phrase})
    if any(word in text for word in STOCK_ADD_WORDS):
        return Plan(tool="receive_delivery", arguments={"product_name": phrase, "quantity": quantity})
    return Plan(tool="adjust_stock", arguments={"product_name": phrase, "quantity": quantity, "reason": "count"})


def _catalog_plan(text: str, tokens: list[str], language: Language) -> Plan | None:
    if any(word in text for word in SCAN_SHELF_WORDS):
        return Plan(tool="scan_catalog", arguments={})
    phrase = _product_phrase(tokens)
    wants_price = any(word in text for word in PRICE_CHANGE_WORDS) or any(
        word in text for word in PRICE_WORDS
    )
    if wants_price and _amount_paise(tokens) and phrase:
        return Plan(tool="set_price", arguments={"product_name": phrase, "price_paise": _amount_paise(tokens)})
    if any(word in text for word in ADD_PRODUCT_WORDS) and _amount_paise(tokens) and phrase:
        return Plan(
            tool="add_product",
            arguments={
                "product_name": phrase,
                "price_paise": _amount_paise(tokens),
                "stock_qty": _stock_number(tokens),
            },
        )
    if any(word in text for word in ALIAS_WORDS) and phrase:
        return Plan(tool="add_alias", arguments={"product_name": phrase, "aliases": [phrase]})
    if any(word in text for word in REMOVE_WORDS) and phrase:
        return Plan(tool="disable_product", arguments={"product_name": phrase})
    return None


def _suppliers_plan(text: str, tokens: list[str], language: Language) -> Plan | None:
    phrase = _phrase_without(tokens, SUPPLIER_STOP)
    if any(word in text for word in SCAN_CARD_WORDS):
        return Plan(tool="scan_supplier", arguments={})
    if spoken.says(text, SUPPLIER_DUES_WORDS):
        return Plan(tool="supplier_dues", arguments={})
    if spoken.says(text, SUPPLIER_PAY_WORDS) and _amount_paise(tokens, limit=10**9) and phrase:
        return Plan(
            tool="pay_supplier",
            arguments={"supplier_name": _namecase(phrase), "amount_paise": _amount_paise(tokens, limit=10**9)},
        )
    if any(word in text for word in LINK_WORDS):
        product = _product_phrase(tokens)
        if phrase and product:
            return Plan(
                tool="link_product_supplier",
                arguments={
                    "supplier_name": _namecase(phrase),
                    "product_name": product,
                    "usual_price_paise": _amount_paise(tokens) or 100,
                },
            )
    if any(word in text for word in SUPPLIER_ADD_WORDS) and phrase:
        return Plan(tool="add_supplier", arguments={"name": _namecase(phrase)})
    if any(word in text for word in UPDATE_WORDS) and phrase:
        return Plan(tool="update_supplier", arguments={"supplier_name": _namecase(phrase)})
    return None


def _order_plan(text: str, tokens: list[str], language: Language) -> Plan | None:
    if spoken.says(text, REORDER_WORDS):
        return Plan(tool="reorder_suggest", arguments={})
    if any(word in text for word in SEND_WORDS):
        return Plan(tool="send_order", arguments={})
    phrase = _product_phrase(tokens)
    if any(word in text for word in UPDATE_WORDS) and phrase:
        return Plan(tool="edit_order", arguments={"product_name": phrase, "quantity": _quantity(tokens)})
    if phrase:
        return Plan(
            tool="draft_order",
            arguments={"items": [{"product_name": phrase, "quantity": _quantity(tokens)}]},
        )
    return Plan(tool="draft_order", arguments={})


def _inbox_plan(text: str, tokens: list[str], language: Language) -> Plan | None:
    if spoken.says(text, NO_WORDS):
        return Plan(tool="reject", arguments={})
    if spoken.says(text, YES_WORDS):
        return Plan(tool="approve", arguments={})
    return Plan(tool="next_item", arguments={})
