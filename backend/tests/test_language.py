"""Spoken-language detection: Whisper guesses, the script decides."""

from app.language import detect_language, from_whisper


def test_devanagari_marathi_beats_hindi_by_markers():
    assert detect_language("दोन किलो साखर विकली, आहे का?") == "mr"
    assert detect_language("दो किलो चीनी बेच दी है") == "hi"


def test_english_by_markers():
    assert detect_language("how much stock is left today") == "en"


def test_no_signal_falls_back_to_the_hint():
    assert detect_language("sugar", hint="mr") == "mr"
    assert detect_language("", hint="hi") is None


def test_whisper_hindi_guess_corrected_to_marathi():
    text = "दोन किलो साखर विकली झाले"
    assert from_whisper("hindi", text, hint="hi") == "mr"


def test_whisper_marathi_guess_corrected_to_hindi():
    text = "दो किलो चीनी बेच दी, नहीं"
    assert from_whisper("marathi", text, hint="mr") == "hi"


def test_whisper_english_is_kept():
    assert from_whisper("english", "sold two kilos of sugar", hint="hi") == "en"
