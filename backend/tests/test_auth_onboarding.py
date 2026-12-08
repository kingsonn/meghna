"""Sign-up as the owner lives it: language, name, spoken number, PIN — and nothing written early.

Two rules under test: a phone nobody signed up is never handed a shop, and a sign-up that is
abandoned or refused leaves no shop, owner or credential behind. The functions are called directly
for the state they leave, and through the API for the session cookie a browser actually gets.
"""

import json

import pytest
from sqlalchemy import text

from app.db import SessionLocal

PHONE = "9000031111"
PIN = "8152"
DEVICE = "onboard-dev-a"


def call(function: str, *args):
    with SessionLocal() as db:
        value = db.execute(
            text(f"select {function}({', '.join(f':a{i}' for i in range(len(args)))})"),
            {f"a{i}": v for i, v in enumerate(args)},
        ).scalar()
        db.commit()
    return json.loads(json.dumps(value))


def cleanup(*devices: str) -> None:
    with SessionLocal() as db:
        for device in devices:
            db.execute(text("delete from onboarding_sessions where device_id = :d"), {"d": device})
            db.execute(text("delete from auth_attempts where device_id = :d"), {"d": device})
        db.execute(text("delete from auth_attempts where phone like '900003%'"))
        db.execute(text("delete from auth_sessions where owner_id in (select id from owners where phone like '900003%')"))
        db.execute(text("delete from owners where phone like '900003%'"))
        db.execute(text("delete from shops where slug like 'shop-%'"))
        db.execute(text("delete from audit_log where action in ('owner_registered', 'language_changed')"))
        db.commit()


@pytest.fixture(autouse=True)
def clean_books():
    cleanup(DEVICE, "onboard-dev-b", "onboard-dev-proto")
    yield
    cleanup(DEVICE, "onboard-dev-b", "onboard-dev-proto")


def sign_up(device=DEVICE, phone=PHONE, pin=PIN, name="Asha Devi", language="hi", secondary="mr"):
    started = call("meghna_onboarding_start", device)
    assert started["ok"] is True, started
    details = call("meghna_onboarding_update", started["token"], name, phone, language, secondary)
    assert details["ok"] is True, details
    return call("meghna_owner_register_new", started["token"], pin, "Asha Kirana", "Asha phone", "android")


def shop_count() -> int:
    with SessionLocal() as db:
        return db.execute(text("select count(*) from shops")).scalar()


def test_an_unknown_phone_is_asked_to_choose_and_sign_up_creates_one_shop():
    before = shop_count()
    status = call("meghna_device_status", DEVICE)
    assert status["known"] is False
    assert status["needs_choice"] is True
    assert status["needs_login"] is False and status["needs_registration"] is False

    started = call("meghna_onboarding_start", DEVICE)
    assert started["step"] == "name" and len(started["token"]) == 64

    details = call("meghna_onboarding_update", started["token"], "Asha Devi", "90000 31111", "mr", "hi")
    assert details["phone"] == PHONE, "spaces and the country code are folded away"
    assert details["phone_digits"] == list(PHONE)
    assert details["language"] == "mr" and details["secondary_language"] == "hi"
    assert details["step"] == "pin"

    result = call("meghna_owner_register_new", started["token"], PIN, "Asha Kirana", "Asha phone", "android")
    assert result["ok"] is True, result
    assert result["shop"]["name"] == "Asha Kirana"
    assert result["shop"]["language"] == "mr" and result["shop"]["secondary_language"] == "hi"
    assert result["owner"]["phone"] == PHONE
    assert shop_count() == before + 1

    with SessionLocal() as db:
        shop = db.execute(text(
            "select shop_setup.status from shop_setup join shops on shops.id = shop_setup.shop_id "
            "where shops.id = :id"), {"id": result["shop"]["id"]}).scalar()
        owner_id, bound, revoked = db.execute(text(
            "select owner_id, revoked_at is null, revoked_at from devices where device_id = :d"),
            {"d": DEVICE}).one()
        pin_hash = db.execute(text(
            "select pin_hash from owner_credentials where owner_id = :id"), {"id": owner_id}).scalar()
    assert shop == "pending", "a new shop still walks the first-run stock setup"
    assert bound is True
    assert pin_hash.startswith("$2")

    again = call("meghna_device_status", DEVICE)
    assert again["known"] is True and again["has_owner"] is True
    assert again["needs_login"] is True and again["needs_registration"] is False
    assert again["shop_name"] == "Asha Kirana"
    assert call("meghna_onboarding_start", DEVICE)["error"]["code"] == "already_registered"
    assert call("meghna_owner_login", PHONE, PIN, "onboard-dev-b", "Phone", "android", None, "")["ok"] is True


def test_an_abandoned_or_refused_sign_up_writes_nothing():
    before = shop_count()
    started = call("meghna_onboarding_start", DEVICE)

    incomplete = call("meghna_owner_register_new", started["token"], PIN)
    assert incomplete["error"]["code"] == "invalid_name"

    named = call("meghna_onboarding_update", started["token"], "Asha Devi", None, "mr", None)
    assert named["ok"] is True and named["step"] == "phone"
    assert call("meghna_owner_register_new", started["token"], PIN)["error"]["code"] == "invalid_phone"

    call("meghna_onboarding_update", started["token"], None, PHONE, None, None)
    weak = call("meghna_owner_register_new", started["token"], "1234")
    assert weak["error"]["code"] == "weak_pin"

    assert shop_count() == before
    with SessionLocal() as db:
        assert db.execute(text("select count(*) from owners where phone like '900003%'")).scalar() == 0
    assert call("meghna_onboarding_update", "not-a-token", None, PHONE)["error"]["code"] == "onboarding_expired"


def test_a_number_that_already_has_a_shop_must_log_in():
    sign_up()
    other = call("meghna_onboarding_start", "onboard-dev-b")
    taken = call("meghna_onboarding_update", other["token"], "Someone Else", PHONE)
    assert taken["error"]["code"] == "phone_in_use"


def test_a_prototype_shop_is_claimed_not_duplicated():
    """Phones that used the app before login have a shop and no owner: sign-up keeps that shop."""
    with SessionLocal() as db:
        shop_id = db.execute(text(
            "insert into shops (slug, name, owner_name, currency) values ('shop-proto-claim', 'Purana Dukaan', '', 'INR') "
            "returning id")).scalar()
        db.execute(text(
            "insert into devices (device_id, shop_id, label, platform) values ('onboard-dev-proto', :id, '', '')"),
            {"id": shop_id})
        db.commit()

    status = call("meghna_device_status", "onboard-dev-proto")
    assert status["known"] is True and status["needs_registration"] is True and status["needs_login"] is False

    started = call("meghna_onboarding_start", "onboard-dev-proto")
    call("meghna_onboarding_update", started["token"], "Asha Devi", PHONE, "hi", None)
    result = call("meghna_owner_register_new", started["token"], PIN, "", "", "")
    assert result["ok"] is True, result
    assert result["shop"]["id"] == shop_id
    assert result["shop"]["name"] == "Purana Dukaan", "a name the shop already had is not overwritten"
    assert result["shop"]["secondary_language"] is None


def test_the_language_pair_can_change_without_a_pin():
    signed_in = sign_up()
    changed = call("meghna_owner_set_language", signed_in["token"], "en", "mr")
    assert changed == {"ok": True, "language": "en", "secondary_language": "mr"}
    assert call("meghna_owner_set_language", signed_in["token"], "fr")["error"]["code"] == "invalid_language"
    assert call("meghna_owner_set_language", "nope", "hi")["error"]["code"] == "no_session"

    with SessionLocal() as db:
        language, secondary = db.execute(text(
            "select preferred_language, secondary_language from shops where id = :id"),
            {"id": signed_in["shop"]["id"]}).one()
    assert (language, secondary) == ("en", "mr")


def test_the_api_sets_a_cookie_and_binds_the_shop_to_it(client):
    headers = {"X-Device-Id": DEVICE}
    assert client.get("/api/meta", headers=headers).status_code == 401, "a new phone gets no shop"

    started = client.post("/api/auth/register/start", headers=headers)
    assert started.status_code == 200, started.text
    token = started.json()["token"]

    details = client.post(
        "/api/auth/register/details",
        headers=headers,
        json={"token": token, "name": "Asha Devi", "phone": PHONE, "language": "mr"},
    )
    assert details.status_code == 200, details.text

    finished = client.post(
        "/api/auth/register/finish",
        headers=headers,
        json={"token": token, "pin": PIN, "shop_name": "Asha Kirana"},
    )
    assert finished.status_code == 200, finished.text
    assert "meghna_session" in finished.cookies

    status = client.get("/api/auth/status", headers=headers).json()
    assert status["signed_in"] is True
    assert status["shop"]["name"] == "Asha Kirana"
    assert status["language"] == "mr"

    meta = client.get("/api/meta", headers=headers)
    assert meta.status_code == 200, meta.text
    assert meta.json()["shop"]["name"] == "Asha Kirana", "the cookie, not the device id, picks the shop"

    # A cookie alone is not enough to act: the phone that signed in has to name itself too.
    assert client.post("/api/auth/logout", headers={"X-Device-Id": "some-other-phone"}).status_code == 403
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/meta", headers=headers).status_code == 200, "a bound phone still knows its shop"
    assert client.get("/api/auth/status", headers=headers).json()["signed_in"] is False
