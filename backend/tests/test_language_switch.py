"""The reply follows the language the owner is actually speaking, and settles without a lag.

Sarvam reports a language per transcript (`Transcript.language`). `assess` weighs that evidence and
`next_language` decides; nothing here calls a provider, so switching costs no network time.
"""

from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.language import SpokenLanguage, assess, next_language
from app.orchestrator.session_manager import SessionState, SessionStore


def test_devanagari_after_english_switches_at_once():
    assert assess("दो किलो चीनी बेच दी", hint="en") == SpokenLanguage("hi", strong=True)


def test_one_roman_word_inside_hindi_does_not_flip():
    """'do kilo sugar' is a Hindi sentence with an English product name, not an English turn."""
    assert assess("sugar stock", hint="hi") == SpokenLanguage("en")
    language, candidate, streak = next_language("hi", assess("sugar stock", hint="hi"))
    assert (language, candidate, streak) == ("hi", "en", 1)


def test_two_roman_turns_in_a_row_switch():
    spoken = assess("sold two kilos of sugar today", hint="hi")
    assert spoken == SpokenLanguage("en", strong=True)
    assert next_language("hi", spoken)[0] == "en"


def test_mixed_hinglish_is_a_hint_not_proof():
    """"stock check karo please" has English words and a Hindi verb; it must not switch at once."""
    assert assess("stock check karo please", hint="hi") == SpokenLanguage("en")
    assert next_language("hi", assess("stock check karo please", hint="hi"))[0] == "hi"


def test_a_single_weak_hint_needs_a_second_turn():
    first = next_language("hi", SpokenLanguage("mr"))
    assert first == ("hi", "mr", 1)
    assert next_language("hi", SpokenLanguage("mr"), candidate=first[1], streak=first[2]) == ("mr", None, 0)


def test_a_different_hint_replaces_the_candidate():
    assert next_language("hi", SpokenLanguage("en"), candidate="mr", streak=1) == ("hi", "en", 1)


def test_silence_and_number_only_lines_change_nothing():
    assert assess("", hint="hi") == SpokenLanguage()
    assert next_language("mr", SpokenLanguage(), candidate="hi", streak=1) == ("mr", "hi", 1)


def test_marathi_markers_win_over_hindi_hint():
    assert assess("दोन किलो साखर विकली, आहे का?", hint="hi") == SpokenLanguage("mr", strong=True)


def test_english_stays_english_when_confirmed():
    assert next_language("en", SpokenLanguage("en")) == ("en", None, 0)


def test_session_hears_and_keeps_the_waiting_evidence():
    state = SessionState(id="s1", shop_id=1, language="hi")
    state.hear("sugar stock")
    assert (state.language, state.language_candidate, state.language_streak) == ("hi", "en", 1)
    state.hear("sugar price")
    assert (state.language, state.language_candidate, state.language_streak) == ("en", None, 0)


def test_an_explicit_choice_clears_the_evidence():
    state = SessionState(id="s1", shop_id=1, language="hi", language_candidate="en", language_streak=1)
    state.speak_language("mr")
    assert (state.language, state.language_candidate, state.language_streak) == ("mr", None, 0)


def test_the_waiting_evidence_survives_a_restart(client: TestClient):
    """A second worker or a restart must not need the owner to say it twice again."""
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    store = SessionStore()
    with SessionLocal() as db:
        state = store.get(db, session_id)
        state.hear("sugar stock")
        store.save(db, state)

        reloaded = store.get(db, session_id)
        assert (reloaded.language, reloaded.language_candidate, reloaded.language_streak) == ("hi", "en", 1)


def test_a_typed_turn_keeps_the_spoken_language(client: TestClient):
    """Detection is for speech: typing an English product name must not change how she answers."""
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    response = client.post(
        f"/api/sessions/{session_id}/turn",
        data={"text": "sold two kilos of sugar today", "language": "hi"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["language"] == "hi"


def test_the_reply_uses_the_language_the_session_heard(client: TestClient):
    """A session that has switched to Marathi answers in Marathi — the templates follow the state."""
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    store = SessionStore()
    with SessionLocal() as db:
        state = store.get(db, session_id)
        state.hear("दोन किलो साखर विकली, आहे का?")
        store.save(db, state)
    assert state.language == "mr"

    response = client.post(
        f"/api/sessions/{session_id}/turn",
        data={"text": "किती स्टॉक आहे", "language": "mr"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["language"] == "mr"
