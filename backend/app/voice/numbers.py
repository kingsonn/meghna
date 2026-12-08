"""Read a mobile number out of what the owner said.

A shopkeeper does not type: they say "नौ आठ सात छह …" or "ninety eight seventy six …", or hold the
phone while dictating the way they always do. The speech provider returns words, so this module turns
number words — Devanagari or Latin, single digits or the 21-99 compounds — into the digits the keypad
would have produced. Anything it is not sure about is dropped rather than guessed: the number is read
back digit by digit before the door uses it.
"""

from __future__ import annotations

import unicodedata

from app.schemas import Language

# 0-99 as the three languages say them. A spoken number always means its digits ("अट्ठानवे" -> 98 ->
# 9, 8), because a mobile number is read digit by digit.
_HI: dict[str, int] = {
    'शून्य': 0, 'जीरो': 0, 'ज़ीरो': 0, 'झिरो': 0, 'सिफ़र': 0,
    'एक': 1, 'दो': 2, 'तीन': 3, 'चार': 4, 'पाँच': 5, 'पांच': 5,
    'छह': 6, 'छः': 6, 'छे': 6, 'सात': 7, 'आठ': 8, 'नौ': 9,
    'दस': 10, 'ग्यारह': 11, 'बारह': 12, 'तेरह': 13, 'चौदह': 14, 'पंद्रह': 15,
    'सोलह': 16, 'सत्रह': 17, 'अठारह': 18, 'उन्नीस': 19,
    'बीस': 20, 'इक्कीस': 21, 'बाईस': 22, 'तेईस': 23, 'चौबीस': 24, 'पच्चीस': 25,
    'छब्बीस': 26, 'सत्ताईस': 27, 'अट्ठाईस': 28, 'उनतीस': 29,
    'तीस': 30, 'इकतीस': 31, 'बत्तीस': 32, 'तैंतीस': 33, 'चौंतीस': 34, 'पैंतीस': 35,
    'छत्तीस': 36, 'सैंतीस': 37, 'अड़तीस': 38, 'उनतालीस': 39,
    'चालीस': 40, 'इकतालीस': 41, 'बयालीस': 42, 'तैंतालीस': 43, 'चवालीस': 44,
    'पैंतालीस': 45, 'छियालीस': 46, 'सैंतालीस': 47, 'अड़तालीस': 48, 'उनचास': 49,
    'पचास': 50, 'इक्यावन': 51, 'बावन': 52, 'तिरपन': 53, 'चौवन': 54, 'पचपन': 55,
    'छप्पन': 56, 'सत्तावन': 57, 'अट्ठावन': 58, 'उनसठ': 59,
    'साठ': 60, 'इकसठ': 61, 'बासठ': 62, 'तिरसठ': 63, 'चौंसठ': 64, 'पैंसठ': 65,
    'छियासठ': 66, 'सड़सठ': 67, 'अड़सठ': 68, 'उनहत्तर': 69,
    'सत्तर': 70, 'इकहत्तर': 71, 'बहत्तर': 72, 'तिहत्तर': 73, 'चौहत्तर': 74,
    'पचहत्तर': 75, 'छिहत्तर': 76, 'सतहत्तर': 77, 'अठहत्तर': 78, 'उन्यासी': 79,
    'अस्सी': 80, 'इक्यासी': 81, 'बयासी': 82, 'तिरासी': 83, 'चौरासी': 84,
    'पचासी': 85, 'छियासी': 86, 'सत्तासी': 87, 'अट्ठासी': 88, 'नवासी': 89,
    'नब्बे': 90, 'इक्यानवे': 91, 'बानवे': 92, 'तिरानवे': 93, 'चौरानवे': 94,
    'पंचानवे': 95, 'छियानवे': 96, 'सत्तानवे': 97, 'अट्ठानवे': 98, 'अठानवे': 98, 'निन्यानवे': 99,
}

_MR: dict[str, int] = {
    'शून्य': 0, 'झिरो': 0, 'पाच': 5, 'सहा': 6, 'दोन': 2, 'नऊ': 9,
    'अकरा': 11, 'बारा': 12, 'तेरा': 13, 'चौदा': 14, 'पंधरा': 15,
    'सोळा': 16, 'सतरा': 17, 'अठरा': 18, 'एकोणीस': 19,
    'वीस': 20, 'एकवीस': 21, 'बावीस': 22, 'तेवीस': 23, 'चोवीस': 24, 'पंचवीस': 25,
    'सव्वीस': 26, 'सत्तावीस': 27, 'अठ्ठावीस': 28, 'एकोणतीस': 29,
    'तीस': 30, 'एकतीस': 31, 'बत्तीस': 32, 'तेहतीस': 33, 'चौतीस': 34, 'पस्तीस': 35,
    'छत्तीस': 36, 'सदतीस': 37, 'अडतीस': 38, 'एकोणचाळीस': 39,
    'चाळीस': 40, 'एक्केचाळीस': 41, 'बेचाळीस': 42, 'त्रेचाळीस': 43, 'चव्वेचाळीस': 44,
    'पंचेचाळीस': 45, 'सेहेचाळीस': 46, 'सत्तेचाळीस': 47, 'अठ्ठेचाळीस': 48, 'एकोणपन्नास': 49,
    'पन्नास': 50, 'एक्कावन्न': 51, 'बावन्न': 52, 'त्रेपन्न': 53, 'चौपन्न': 54, 'पंचावन्न': 55,
    'छप्पन्न': 56, 'सत्तावन्न': 57, 'अठ्ठावन्न': 58, 'एकोणसाठ': 59,
    'साठ': 60, 'एकसष्ट': 61, 'बासष्ट': 62, 'त्रेसष्ट': 63, 'चौसष्ट': 64, 'पासष्ट': 65,
    'सहासष्ट': 66, 'सदुसष्ट': 67, 'अडुसष्ट': 68, 'एकोणसत्तर': 69,
    'सत्तर': 70, 'एक्काहत्तर': 71, 'बाहत्तर': 72, 'त्र्याहत्तर': 73, 'चौऱ्याहत्तर': 74,
    'पंच्याहत्तर': 75, 'शहात्तर': 76, 'सत्याहत्तर': 77, 'अठ्ठ्याहत्तर': 78, 'एकोणऐंशी': 79,
    'ऐंशी': 80, 'एक्क्याऐंशी': 81, 'ब्याऐंशी': 82, 'त्र्याऐंशी': 83, 'चौऱ्याऐंशी': 84,
    'पंच्याऐंशी': 85, 'शहाऐंशी': 86, 'सत्त्याऐंशी': 87, 'अठ्ठ्याऐंशी': 88, 'एकोणनव्वद': 89,
    'नव्वद': 90, 'एक्याण्णव': 91, 'ब्याण्णव': 92, 'त्र्याण्णव': 93, 'चौऱ्याण्णव': 94,
    'पंच्याण्णव': 95, 'शहाण्णव': 96, 'सत्त्याण्णव': 97, 'अठ्ठ्याण्णव': 98, 'नव्व्याण्णव': 99,
}

_EN: dict[str, int] = {
    'zero': 0, 'oh': 0, 'o': 0, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5,
    'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12,
    'thirteen': 13, 'fourteen': 14, 'fifteen': 15, 'sixteen': 16, 'seventeen': 17,
    'eighteen': 18, 'nineteen': 19, 'twenty': 20, 'thirty': 30, 'forty': 40, 'fifty': 50,
    'sixty': 60, 'seventy': 70, 'eighty': 80, 'ninety': 90,
}

# "नब्बे" is one word in Hindi already; English says "ninety eight", so the tens and unit are joined
# before the digits are taken.
_TENS: dict[Language, dict[str, int]] = {
    'hi': {},
    'mr': {},
    'en': {word: value for word, value in _EN.items() if value >= 20 and value % 10 == 0},
}

# Hindi words mixed into Marathi: a Marathi owner often says a number in Hindi and the value is the
# same, so both tables answer rather than making them repeat themselves.
_WORDS: dict[Language, dict[str, int]] = {
    'hi': _HI,
    'mr': {**_HI, **_MR},
    'en': _EN,
}

_REPEAT = {
    'hi': {'double': 2, 'डबल': 2, 'दुगना': 2, 'triple': 3, 'ट्रिपल': 3, 'तिगुना': 3},
    'mr': {'double': 2, 'डबल': 2, 'दुगण': 2, 'triple': 3, 'ट्रिपल': 3, 'तिप्पट': 3},
    'en': {'double': 2, 'triple': 3},
}

_DEVANAGARI_TO_ASCII = str.maketrans('०१२३४५६७८९', '0123456789')

# Filler an owner says around the number ("मेरा नंबर है", "my number is"); dropped before reading.
_FILLER = {
    'मेरा', 'मेरी', 'नंबर', 'नम्बर', 'है', 'हैं', 'जी', 'माझा', 'माझी', 'नंबर', 'आहे',
    'my', 'number', 'is', 'mobile', 'phone', 'it', 'the', 'हैं।', 'please', 'यह', 'ये',
}

_MAX_DIGITS = 10


def digits_in(text: str, language: Language = 'hi') -> str:
    """Every digit the owner said, in order. Empty when nothing number-like was heard."""
    words = _WORDS[language]
    repeat = _REPEAT[language]
    digits: list[str] = []
    pending = 0
    tokens = _tokens(text)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token in repeat:
            # "double nine": the multiplier comes before the digit it doubles, and may also follow
            # one ("nine double" -> 99), so it is resolved when the digit arrives.
            pending = repeat[token] - 1
            continue
        tens = _TENS[language].get(token)
        if tens is not None and index < len(tokens):
            unit = _EN.get(tokens[index])
            if unit is not None and 1 <= unit <= 9:
                digits.extend(str(tens + unit))
                index += 1
                continue
        if token.isdigit():
            digits.extend(token)
            continue
        value = words.get(token)
        if value is not None:
            digits.extend(str(value))
            if pending:
                digits.extend([digits[-1]] * pending)
                pending = 0
    return ''.join(digits)[:_MAX_DIGITS]


def _tokens(text: str) -> list[str]:
    """Words as spoken, keeping the vowel signs (a Devanagari matra is a mark, not a letter)."""
    folded = unicodedata.normalize('NFKC', text or '').translate(_DEVANAGARI_TO_ASCII).lower()
    tokens: list[str] = []
    current: list[str] = []
    for char in folded:
        if char.isdigit() or unicodedata.category(char)[0] in ('L', 'M', 'N'):
            current.append(char)
        elif current:
            tokens.append(''.join(current))
            current = []
    if current:
        tokens.append(''.join(current))
    return [token for token in tokens if token not in _FILLER]


__all__ = ['digits_in']
