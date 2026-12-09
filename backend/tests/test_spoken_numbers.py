"""A spoken mobile number becomes the digits the keypad would have produced.

The door asks for the number out loud for a blind owner, and the speech provider answers in words —
Devanagari or Latin, one digit at a time or the compounds people actually say ("अट्ठानवे",
"ninety eight"). These cases pin the reading, including the words that must be ignored.
"""

from app.voice.numbers import digits_in


def test_hindi_digits_are_read_one_by_one():
    said = "नौ आठ सात छह पाँच चार तीन दो एक शून्य"
    assert digits_in(said, 'hi') == "9876543210"


def test_marathi_digits_are_read_one_by_one():
    said = "नऊ आठ सात सहा पाच चार तीन दोन एक शून्य"
    assert digits_in(said, 'mr') == "9876543210"


def test_english_digits_are_read_one_by_one():
    said = "nine eight seven six five four three two one zero"
    assert digits_in(said, 'en') == "9876543210"


def test_a_hindi_compound_is_split_into_its_digits():
    # "अट्ठानवे" is 98; a phone number uses 9 then 8.
    assert digits_in("अट्ठानवे", 'hi') == "98"
    assert digits_in("इक्कीस", 'hi') == "21"


def test_a_marathi_compound_is_split_into_its_digits():
    assert digits_in("अठ्ठ्याण्णव", 'mr') == "98"


def test_english_tens_and_units_join_before_they_are_split():
    assert digits_in("ninety eight seventy six", 'en') == "9876"


def test_filler_words_are_dropped():
    assert digits_in("मेरा नंबर है नौ आठ सात", 'hi') == "987"
    assert digits_in("my number is nine eight seven", 'en') == "987"


def test_devanagari_numerals_are_digits_too():
    assert digits_in("९८७६५", 'hi') == "98765"


def test_repeating_words_repeat_the_last_digit():
    assert digits_in("double nine", 'en') == "99"
    assert digits_in("डबल नौ", 'hi') == "99"
    assert digits_in("eight zero zero double four", 'en') == "80044"


def test_only_the_first_ten_digits_are_kept():
    assert digits_in("123456789012", 'hi') == "1234567890"


def test_a_sentence_without_numbers_reads_as_nothing():
    assert digits_in("नमस्ते, मेरी दुकान खोलिए", 'hi') == ""
    assert digits_in("", 'en') == ""
