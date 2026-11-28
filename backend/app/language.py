"""Which language was actually spoken. Speech providers guess, Devanagari script confirms.

Whisper's own language detection is a decent first guess, but Marathi and Hindi share Devanagari and
are routinely confused. Script plus function-word markers settle it more reliably, so the assistant
answers in the language the worker used rather than the one the phone's menu was left in.
"""

import re

from app.schemas import Language

# Whole words that only make sense in one language. Romanised words overlap more, so the lists are
# kept to unambiguous markers rather than common conjunctions.
_DEVANAGARI_MARKERS: dict[Language, set[str]] = {
    "mr": {
        "आहे", "आहेत", "नाही", "झाले", "झाला", "झाली", "झालं", "विकले", "विकली", "विकत",
        "द्या", "करा", "नको", "किती", "मला", "तुम्ही", "आणि", "हवे", "चालेल", "कृपया", "साबण",
    },
    "hi": {
        "है", "हैं", "नहीं", "हुआ", "हुई", "हुए", "दिया", "दीजिए", "करो", "मुझे", "आप", "कितना",
        "चाहिए", "बेच", "रुपये", "कृपया", "ठीक", "बताइए", "जोड़िए",
    },
}

_ROMAN_MARKERS: dict[Language, set[str]] = {
    "mr": {"zale", "zala", "zali", "zhale", "ahe", "aahe", "vikle", "vikli", "dya", "kara", "nako", "kiti", "mala", "tumhi"},
    "hi": {"hai", "hain", "hua", "hui", "diya", "karo", "kijiye", "mujhe", "kitna", "chahiye", "bech", "rupaye", "rupees"},
    "en": {"sold", "add", "stock", "price", "credit", "paid", "customer", "packet", "today", "much", "what", "how", "please", "show"},
}

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
# `\w` alone splits Devanagari at the matras (vowel signs), so the range is spelled out.
_WORD = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)
_WHISPER_NAMES = {"hindi": "hi", "marathi": "mr", "english": "en"}


def detect_language(text: str, *, hint: Language | None = None) -> Language | None:
    """Best guess at the language of `text`, or None when there is no usable signal."""
    words = [word.lower() for word in _WORD.findall(text)]
    if not words:
        return None

    if _DEVANAGARI.search(text):
        scores = {lang: sum(word in markers for word in words) for lang, markers in _DEVANAGARI_MARKERS.items()}
        best = max(scores, key=lambda lang: scores[lang])
        if scores[best] > 0 and scores[best] > min(scores.values()):
            return best
        # Devanagari with no deciding marker: trust the hint between Hindi and Marathi.
        return hint if hint in ("hi", "mr") else "hi"

    scores = {lang: sum(word in markers for word in words) for lang, markers in _ROMAN_MARKERS.items()}
    best = max(scores, key=lambda lang: scores[lang])
    if scores[best] >= 2:
        return best
    return hint


def from_whisper(name: str | None, text: str, *, hint: Language) -> Language | None:
    """Combine Whisper's reported language with what the transcript itself shows."""
    reported = _WHISPER_NAMES.get((name or "").strip().lower())
    detected = detect_language(text, hint=reported or hint)
    if reported in ("hi", "mr") and detected in ("hi", "mr"):
        # Script markers disagreeing with Whisper's guess win: Whisper mixes these two up.
        return detected
    return detected or reported
