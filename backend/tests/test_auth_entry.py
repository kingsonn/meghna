"""The door's two questions: does this number exist, and does this phone need only the PIN?

The lookup decides the whole screen — a known number goes to the PIN pad, an unknown one to PIN
setup — so it is tested for what it reads, what it refuses, and what it writes down. A phone the
shop already signed in is tested for logging in with the PIN alone, through the API as a browser
would.
"""

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.api import routes
from app.db import SessionLocal
from app.providers.base import Transcript

SHOP_SLUG = "entry-test-shop"
PHONE = "9000041111"
PIN = "7042"
DEVICE = "entry-dev-a"
NEW_PHONE = "9000042222"


def call(function: str, *args):
    with SessionLocal() as db:
        value = db.execute(
            text(f"select {function}({', '.join(f':a{i}' for i in range(len(args)))})"),
            {f"a{i}": v for i, v in enumerate(args)},
        ).scalar()
        db.commit()
    return json.loads(json.dumps(value))


def cleanup() -> None:
    with SessionLocal() as db:
        db.execute(text("delete from auth_phone_lookups where phone like '900004%' or ip = '203.0.113.7'"))
        db.execute(text("delete from auth_attempts where phone like '900004%' or device_id like 'entry-dev%'"))
        db.execute(text("delete from auth_sessions where owner_id in (select id from owners where phone like '900004%')"))
        db.execute(text("delete from owners where phone like '900004%'"))
        db.execute(text("delete from shops where slug = :slug"), {"slug": SHOP_SLUG})
        db.commit()


@pytest.fixture()
def shop():
    cleanup()
    with SessionLocal() as db:
        shop_id = db.execute(
            text(
                "insert into shops (slug, name, owner_name, currency) values (:slug, 'Entry Test', 'Test', 'INR') "
                "returning id"
            ),
            {"slug": SHOP_SLUG},
        ).scalar()
        db.commit()
    yield shop_id
    cleanup()


def register(device=DEVICE, phone=PHONE):
    return call("meghna_owner_register", SHOP_SLUG, "Asha Devi", phone, PIN, device, "Asha phone", "android")


def test_a_new_number_is_offered_setup_and_a_known_one_the_pin(shop):
    unknown = call("meghna_phone_lookup", NEW_PHONE)
    assert unknown["ok"] is True and unknown["exists"] is False

    assert register()["ok"] is True
    known = call("meghna_phone_lookup", NEW_PHONE)
    assert known["exists"] is False, "a sibling number must not be mistaken for the owner"

    found = call("meghna_phone_lookup", PHONE)
    assert found["exists"] is True
    assert found["owner_name"] == "Asha Devi"
    assert found["shop_name"] == "Entry Test"
    assert found["language"] == "hi"

    # The lookup writes the question down, and says whether it found anybody.
    with SessionLocal() as db:
        rows = db.execute(
            text("select found from auth_phone_lookups where phone = :phone order by id"),
            {"phone": PHONE},
        ).scalars().all()
    assert rows == [True]


def test_the_number_is_read_the_same_however_it_is_typed(shop):
    assert register()["ok"] is True
    for typed in ("+91 90000 41111", "9000041111", "91-9000041111"):
        assert call("meghna_phone_lookup", typed)["exists"] is True, typed


def test_a_short_number_is_refused_and_one_network_is_capped(shop):
    assert call("meghna_phone_lookup", "12345")["error"]["code"] == "invalid_phone"
    assert call("meghna_phone_lookup", "")["error"]["code"] == "invalid_phone"

    for _ in range(30):
        assert call("meghna_phone_lookup", NEW_PHONE, "203.0.113.7")["ok"] is True
    capped = call("meghna_phone_lookup", NEW_PHONE, "203.0.113.7")
    assert capped["error"]["code"] == "rate_limited"


def test_a_bound_phone_signs_in_with_the_pin_alone(shop):
    assert register()["ok"] is True

    stranger = call("meghna_device_login", "entry-dev-unknown", PIN, "Phone", "android", None, "")
    assert stranger["error"]["code"] == "needs_phone"

    wrong = call("meghna_device_login", DEVICE, "1112", "Phone", "android", None, "")
    assert wrong["error"]["code"] == "bad_pin"

    right = call("meghna_device_login", DEVICE, PIN, "Phone", "android", None, "")
    assert right["ok"] is True
    assert right["owner"]["phone"] == PHONE
    assert right["device"]["device_id"] == DEVICE


def test_the_api_answers_the_lookup_and_signs_in_without_the_number(shop, client):
    headers = {"X-Device-Id": DEVICE}
    assert register()["ok"] is True

    told = client.post("/api/auth/phone", json={"phone": PHONE})
    assert told.status_code == 200, told.text
    assert told.json()["exists"] is True
    assert told.json()["owner_name"] == "Asha Devi"

    nobody = client.post("/api/auth/phone", json={"phone": NEW_PHONE})
    assert nobody.status_code == 200 and nobody.json()["exists"] is False

    refused = client.post("/api/auth/login", json={"pin": "1112"}, headers=headers)
    assert refused.status_code == 401 and refused.json()["error"]["code"] == "bad_pin"

    signed = client.post("/api/auth/login", json={"pin": PIN}, headers=headers)
    assert signed.status_code == 200, signed.text
    assert signed.json()["owner"]["phone"] == PHONE
    status = client.get("/api/auth/status", headers=headers).json()
    assert status["signed_in"] is True and status["shop"]["slug"] == SHOP_SLUG


def test_the_lookup_table_is_closed_to_the_public_keys():
    with SessionLocal() as db:
        guarded = db.execute(
            text("select relrowsecurity from pg_class where relname = 'auth_phone_lookups'")
        ).scalar()
        policies = db.execute(
            text("select tablename from pg_policies where tablename = 'auth_phone_lookups'")
        ).scalars().all()
        definer = db.execute(
            text(
                "select proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                "where n.nspname = 'public' and p.proname in ('meghna_phone_lookup', 'meghna_device_login') "
                "and not p.prosecdef"
            )
        ).scalars().all()
    assert guarded is True
    assert policies == []
    assert definer == []


class _Ears:
    """A speech provider that always hears the same thing, so the door's reading can be pinned."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[dict[str, object]] = []

    def transcribe(self, *, audio: bytes, filename: str, language: str) -> Transcript:
        self.calls.append({"audio": len(audio), "filename": filename, "language": language})
        return Transcript(text=self.text, language=language)


def test_the_number_can_be_said_instead_of_typed(monkeypatch, client):
    ears = _Ears("नौ आठ सात छह पाँच चार तीन दो एक शून्य")
    monkeypatch.setattr(routes, "providers", SimpleNamespace(speech=ears))

    heard = client.post(
        "/api/auth/phone/voice",
        files={"audio": ("number.webm", b"RIFF-not-really-audio", "audio/webm")},
        data={"language": "hi"},
    )

    assert heard.status_code == 200, heard.text
    said = heard.json()
    assert said["digits"] == "9876543210"
    assert said["heard"].startswith("नौ")
    assert ears.calls == [{"audio": 21, "filename": "number.webm", "language": "hi"}]


def test_a_recording_with_no_number_in_it_asks_again(monkeypatch, client):
    monkeypatch.setattr(routes, "providers", SimpleNamespace(speech=_Ears("दुकान की आवाज़")))

    quiet = client.post(
        "/api/auth/phone/voice",
        files={"audio": ("number.webm", b"xx", "audio/webm")},
        data={"language": "hi"},
    )

    assert quiet.status_code == 200, quiet.text
    assert quiet.json()["digits"] == ""


def test_the_voice_number_reads_marathi_and_english_too(monkeypatch, client):
    monkeypatch.setattr(
        routes,
        "providers",
        SimpleNamespace(speech=_Ears("nine eight seven six five four three two one zero")),
    )

    heard = client.post(
        "/api/auth/phone/voice",
        files={"audio": ("number.webm", b"xx", "audio/webm")},
        data={"language": "en"},
    )

    assert heard.status_code == 200, heard.text
    assert heard.json()["digits"] == "9876543210"


def test_the_name_is_heard_as_the_words_that_were_said(monkeypatch, client):
    """The door's ear for a name or a language: the transcript comes back untouched."""
    ears = _Ears("रमेश कुमार")
    monkeypatch.setattr(routes, "providers", SimpleNamespace(speech=ears))

    heard = client.post(
        "/api/auth/hear",
        files={"audio": ("answer.webm", b"RIFF-not-really-audio", "audio/webm")},
        data={"language": "hi"},
    )

    assert heard.status_code == 200, heard.text
    assert heard.json() == {"ok": True, "text": "रमेश कुमार"}
    assert ears.calls == [{"audio": 21, "filename": "answer.webm", "language": "hi"}]


def test_silence_is_heard_as_nothing_and_the_door_asks_again(monkeypatch, client):
    ears = _Ears("")
    monkeypatch.setattr(routes, "providers", SimpleNamespace(speech=ears))

    quiet = client.post(
        "/api/auth/hear",
        files={"audio": ("answer.webm", b"", "audio/webm")},
        data={"language": "mr"},
    )

    assert quiet.status_code == 200, quiet.text
    assert quiet.json() == {"ok": True, "text": ""}
