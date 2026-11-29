"""Mock providers: deterministic, offline, no keys. This is the default and the test path."""

import json
import re

from pydantic import ValidationError

from app import messages
from app.providers.base import (
    HistoryTurn,
    InferenceProvider,
    InvoiceDraft,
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
SUPPLIER_PAY_WORDS = ("diya", "diye", "de diye", "paid", "pay", "दिया", "दिए", "दिले", "दिला", "पेमेंट", "payment")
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
    if setup_service.detect_finish(text) and int(state.get("items_count") or 0) > 0:
        return Plan(tool="setup_finish", arguments={})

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
    dropped = set(ORDER_WORDS) | set(ORDER_STATUS_WORDS) | {"ka", "ke", "ki", "karo", "kar", "do", "batao"}
    kept = [token for token in tokens if token not in STOP_WORDS and token not in dropped and not token.isdigit()]
    return " ".join(kept).strip()


def _namecase(name: str) -> str:
    """Keep a spoken name readable: capitalise each word, leave Devanagari untouched."""
    words = []
    for word in name.split():
        words.append(word[:1].upper() + word[1:] if word[:1].isascii() and word[:1].isalpha() else word)
    return " ".join(words)


def _amount_paise(tokens: list[str]) -> int:
    """The rupee amount in a payment sentence, converted to paise. Digits win over number words."""
    for token in tokens:
        if token.isdigit() and 0 < int(token) <= 100_000:
            return int(token) * 100
    for token in tokens:
        if token in NUMBER_WORDS:
            return NUMBER_WORDS[token] * 100
    return 0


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
    ) -> Plan:
        text = transcript.strip().lower()
        if not text:
            return Plan(reply=messages.empty_transcript(language))

        tokens = _tokens(text)

        if shop_context.get("setup") and shop_context["setup"].get("status") != "ready":
            plan = _plan_setup(text, tokens, language, shop_context["setup"])
            if plan is not None:
                return plan

        if any(word in text for word in SUPPLIER_WORDS):
            if any(word in text for word in SUPPLIER_PAY_WORDS) and any(token.isdigit() for token in tokens):
                supplier = _phrase_without(tokens, SUPPLIER_STOP)
                return Plan(
                    tool="pay_supplier",
                    arguments={"supplier_name": supplier or "supplier", "amount_paise": _amount_paise(tokens)},
                )
            return Plan(tool="supplier_dues", arguments={})

        if any(word in text for word in EXPIRY_WORDS):
            return Plan(tool="expiry_check", arguments={})

        if any(word in text for word in REORDER_WORDS):
            return Plan(tool="reorder_suggest", arguments={})

        if any(word in text for word in PRICE_CHANGE_WORDS) and _amount_paise(tokens):
            phrase = _phrase_without(tokens, PRICE_CHANGE_STOP)
            if phrase:
                return Plan(
                    tool="change_price",
                    arguments={"product_name": phrase, "price_paise": _amount_paise(tokens)},
                )

        if any(word in text for word in ADD_PRODUCT_WORDS) and _amount_paise(tokens):
            name = _phrase_without(tokens, ADD_PRODUCT_STOP)
            if name:
                return Plan(
                    tool="add_product",
                    arguments={
                        "product_name": name,
                        "price_paise": _amount_paise(tokens),
                        "stock_qty": _stock_number(tokens),
                    },
                )

        if any(word in text for word in ORDER_WORDS):
            if any(word in text for word in DELIVERY_WORDS):
                customer = _phrase_without(tokens, ORDER_STOP | set(DELIVERY_WORDS))
                if not customer:
                    return Plan(reply=messages.order_needs_customer(language))
                return Plan(tool="deliver_order", arguments={"customer_name": _namecase(customer)})
            if any(word in text for word in ORDER_STATUS_WORDS):
                return Plan(tool="list_orders", arguments={})
            customer, rest = _order_parts(text)
            product = _product_phrase(_tokens(rest))
            if not customer or not product:
                return Plan(reply=messages.order_needs_customer(language))
            return Plan(
                tool="place_order",
                arguments={
                    "customer_name": _namecase(customer),
                    "product_name": product,
                    "quantity": _quantity(_tokens(rest)) or 1,
                },
            )

        if any(word in text for word in SALE_WORDS):
            phrase = _product_phrase(tokens)
            if not phrase:
                return Plan(reply=messages.missing_product(language))
            return Plan(
                tool="record_sale",
                arguments={
                    "product_name": phrase,
                    "quantity": _quantity(tokens),
                    "payment_mode": _payment_mode(text),
                },
            )

        if any(word in text for word in PAYMENT_WORDS) and any(token.isdigit() for token in tokens):
            phrase = _product_phrase(tokens)
            if not phrase:
                return Plan(reply=messages.credit_needs_customer(language))
            return Plan(
                tool="record_credit_payment",
                arguments={"customer_name": phrase, "amount_paise": _amount_paise(tokens)},
            )

        if any(word in text for word in OUTSTANDING_WORDS):
            phrase = _product_phrase(tokens)
            return Plan(tool="customer_outstanding", arguments={"customer_name": phrase or None})

        if any(word in text for word in STOCK_WORDS) or any(word in text for word in STOCK_ADD_WORDS):
            phrase = _product_phrase(tokens)
            if not phrase:
                return Plan(reply=messages.missing_product(language))
            quantity = _quantity(tokens)
            if any(word in text for word in STOCK_ADD_WORDS):
                return Plan(
                    tool="update_stock",
                    arguments={"product_name": phrase, "quantity": quantity, "mode": "add"},
                )
            if any(word in text for word in QUESTION_WORDS):
                return Plan(tool="check_stock", arguments={"product_name": phrase})
            return Plan(
                tool="update_stock",
                arguments={"product_name": phrase, "quantity": quantity, "mode": "set"},
            )

        if any(word in text for word in PRICE_WORDS):
            phrase = _product_phrase(tokens)
            if phrase:
                return Plan(tool="lookup_price", arguments={"product_name": phrase})

        if any(word in text for word in SHOP_WORDS) or text.endswith("?"):
            return Plan(tool="get_shop_info", arguments={})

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

    def read_invoice(self, *, image: bytes, mime_type: str, language: Language) -> InvoiceDraft:
        try:
            payload = json.loads(image.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderError(
                "Mock mode cannot read photos. Upload a JSON invoice, or set INFERENCE_PROVIDER=gemini_vision."
            ) from exc
        try:
            draft = InvoiceDraft.model_validate(payload)
        except ValidationError as exc:
            raise ProviderError("That invoice JSON is missing supplier, quantity or unit cost.") from exc
        if not draft.lines:
            raise ProviderError("That invoice JSON has no line items.")
        return draft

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
                "Mock mode cannot see the camera. Set INFERENCE_PROVIDER=gemini_vision to read photos."
            )
        return SceneRead(
            kind="other",
            summary=f"The phone detector is pointing at: {', '.join(hints[:4])}.",
            items=list(hints[:8]),
        )
