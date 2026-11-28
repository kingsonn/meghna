"""Mock providers: deterministic, offline, no keys. This is the default and the test path."""

import json
import re

from pydantic import ValidationError

from app import messages
from app.providers.base import HistoryTurn, InferenceProvider, InvoiceDraft, Plan, ToolDoc, Transcript
from app.schemas import Language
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

WORD_RE = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)


def _tokens(text: str) -> list[str]:
    return WORD_RE.findall(text.lower())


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
    kept = [token for token in tokens if token not in STOP_WORDS and not token.isdigit()]
    return " ".join(kept).strip()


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
