"""Deterministic formatting helpers. Money is integer paise everywhere; formatting is the last step."""

from app.schemas import Language

_RUPEES_NUMERALS = {
    "hi": ["शून्य", "एक", "दो", "तीन", "चार", "पांच", "छह", "सात", "आठ", "नौ", "दस"],
    "mr": ["शून्य", "एक", "दोन", "तीन", "चार", "पाच", "सहा", "सात", "आठ", "नऊ", "दहा"],
    "en": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"],
}


def format_rupees(paise: int, language: Language = "en") -> str:
    """Format integer paise for display: 4250 -> '₹42.50'. Deterministic, no locale surprises."""
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    rupees, remainder = divmod(paise, 100)
    if remainder == 0:
        return f"{sign}₹{rupees:,}"
    return f"{sign}₹{rupees:,}.{remainder:02d}"


def spoken_rupees(paise: int, language: Language = "en") -> str:
    """Spoken amount: whole-rupee amounts are read as a plain number, paise are appended."""
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    rupees, remainder = divmod(paise, 100)
    word = {"hi": "रुपये", "mr": "रुपये", "en": "rupees"}[language]
    if remainder == 0:
        return f"{sign}{rupees} {word}"
    return f"{sign}{rupees} {word} {remainder} पैसे" if language != "en" else f"{sign}{rupees} {word} and {remainder} paise"


def spoken_count(value: int, language: Language = "en") -> str:
    numerals = _RUPEES_NUMERALS[language]
    if 0 <= value < len(numerals):
        return numerals[value]
    return str(value)


_UNIT_WORDS: dict[str, dict[Language, str]] = {
    "kg": {"hi": "किलो", "mr": "किलो", "en": "kg"},
    "packet": {"hi": "पैकेट", "mr": "पॅकेट", "en": "packet"},
    "pc": {"hi": "नग", "mr": "नग", "en": "piece"},
    "litre": {"hi": "लीटर", "mr": "लिटर", "en": "litre"},
}


def localised_unit(unit: str, language: Language) -> str:
    return _UNIT_WORDS.get(unit, {}).get(language, unit)


def localised_product_name(name: str, name_hi: str, name_mr: str, language: Language) -> str:
    """Speak the product the way the worker does: Hindi name for Hindi, Marathi for Marathi."""
    if language == "hi" and name_hi:
        return name_hi
    if language == "mr" and name_mr:
        return name_mr
    return name

