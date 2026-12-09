"""Login schema: a phone number, a 4-digit PIN, a hashed session token and a lockout that holds.

These call the Postgres functions the API will call (`meghna_owner_*`) and read the rows back, so a
change to 0020_auth.sql that weakens the hash, the lockout or the device cap fails here.
"""

import json

import pytest
from sqlalchemy import text

from app.db import SessionLocal

SHOP_SLUG = "auth-test-shop"
PHONE = "9000011111"
PIN = "7042"


def call(name: str, *args):
    with SessionLocal() as db:
        value = db.execute(text(f"select {name}({', '.join(f':a{i}' for i in range(len(args)))})"),
                           {f"a{i}": v for i, v in enumerate(args)}).scalar()
        db.commit()
    return json.loads(json.dumps(value))


@pytest.fixture()
def shop():
    with SessionLocal() as db:
        db.execute(text("delete from auth_attempts where phone like '900001%'"))
        db.execute(text("delete from owners where phone like '900001%'"))
        db.execute(text("delete from audit_log where shop_id in (select id from shops where slug like 'auth-test%')"))
        db.execute(text("delete from auth_sessions where shop_id in (select id from shops where slug like 'auth-test%')"))
        # devices hang off shops with cascade, so the shop delete takes them along.
        db.execute(text("delete from shops where slug like 'auth-test%'"))
        shop_id = db.execute(text(
            "insert into shops (slug, name, owner_name, currency) values (:slug, 'Auth Test', 'Test', 'INR') "
            "returning id"), {"slug": SHOP_SLUG}).scalar()
        db.commit()
    yield shop_id
    with SessionLocal() as db:
        db.execute(text("delete from auth_attempts where phone like '900001%'"))
        db.execute(text("delete from owners where phone like '900001%'"))
        db.execute(text("delete from audit_log where shop_id = :id"), {"id": shop_id})
        db.execute(text("delete from shops where id = :id"), {"id": shop_id})
        db.commit()


def register(device="dev-a", pin=PIN, phone=PHONE):
    return call("meghna_owner_register", SHOP_SLUG, "Asha Devi", phone, pin, device, "Asha phone", "android")


def login(device="dev-a", pin=PIN, phone=PHONE):
    return call("meghna_owner_login", phone, pin, device, "Phone", "android", None, "")


def test_register_stores_a_bcrypt_hash_and_a_session_hash(shop):
    result = register()
    assert result["ok"] is True, result
    assert result["owner"]["phone"] == PHONE
    assert len(result["token"]) == 64

    with SessionLocal() as db:
        pin_hash, algo = db.execute(text("select pin_hash, pin_algo from owner_credentials")).one()
        stored_tokens = db.execute(text("select token_hash from auth_sessions")).scalars().all()
        device_owner = db.execute(text("select owner_id from devices where device_id = 'dev-a'")).scalar()
    assert pin_hash.startswith("$2") and algo == "bcrypt"
    assert result["token"] not in stored_tokens
    assert all(len(t) == 64 for t in stored_tokens)
    assert device_owner is not None

    session = call("meghna_owner_session", result["token"])
    assert session["ok"] is True and session["shop"]["slug"] == SHOP_SLUG


def test_weak_pins_and_reused_phone_are_refused(shop):
    for weak in ("0000", "1234", "9876", "2580", "12"):
        assert register(pin=weak)["error"]["code"] == "weak_pin", weak
    assert register()["ok"] is True
    assert register(device="dev-b", phone="9000022222")["error"]["code"] == "already_registered"
    assert call("meghna_owner_register", SHOP_SLUG, "Other", PHONE, "8152", "dev-c")["error"]["code"] in (
        "already_registered", "phone_in_use")


def test_five_wrong_pins_lock_the_account(shop):
    register()
    for left in (4, 3, 2, 1):
        result = login(pin="1112")
        assert result["error"]["code"] == "bad_pin"
        assert result["error"]["attempts_left"] == left
    locked = login(pin="1112")
    assert locked["error"]["code"] == "locked"
    assert locked["error"]["retry_after_seconds"] == 900
    assert login(pin=PIN)["error"]["code"] == "locked", "a locked owner cannot log in with the right PIN"


def test_login_slides_a_session_and_the_device_list_caps_at_five(shop):
    register()
    with SessionLocal() as db:
        db.execute(text("update owners set locked_until = now() - interval '1 minute'"))
        db.commit()
    second = login(device="dev-b")
    assert second["ok"] is True and second["device"]["rebound"] is True

    devices = call("meghna_owner_devices", second["token"])
    assert len(devices["devices"]) == 2
    assert [d["current"] for d in devices["devices"]].count(True) == 1

    for i in range(3, 12):
        result = login(device=f"dev-{i}")
        if not result["ok"]:
            assert result["error"]["code"] == "too_many_devices"
            break
    else:
        pytest.fail("the six-device cap never refused a login")

    with SessionLocal() as db:
        active = db.execute(text("select count(*) from devices where owner_id is not null and revoked_at is null")).scalar()
    assert active == 5


def test_changing_the_pin_kills_other_sessions_and_the_old_pin(shop):
    first = register()
    second = login(device="dev-b")
    assert call("meghna_owner_change_pin", second["token"], "9999", "6153")["error"]["code"] == "bad_pin"
    assert call("meghna_owner_change_pin", second["token"], PIN, "1234")["error"]["code"] == "weak_pin"
    assert call("meghna_owner_change_pin", second["token"], PIN, PIN)["error"]["code"] == "same_pin"

    changed = call("meghna_owner_change_pin", second["token"], PIN, "6153", True)
    assert changed["ok"] is True and changed["revoked_sessions"] == 1
    assert call("meghna_owner_session", first["token"])["error"]["code"] == "session_revoked"
    assert login(pin=PIN)["error"]["code"] == "bad_pin"
    assert login(pin="6153")["ok"] is True


def test_logout_and_revoke_device_end_the_session(shop):
    registered = register()
    assert call("meghna_owner_logout", registered["token"])["revoked"] is True
    assert call("meghna_owner_session", registered["token"])["error"]["code"] == "session_revoked"

    keeper = login()
    other = login(device="dev-b")
    assert other["ok"] is True
    revoked = call("meghna_owner_revoke_device", keeper["token"], "dev-b")
    assert revoked["ok"] is True and revoked["current"] is False
    assert call("meghna_owner_session", other["token"])["error"]["code"] == "session_revoked"


def test_new_tables_deny_the_public_keys(shop):
    with SessionLocal() as db:
        unprotected = db.execute(text("""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public' and c.relkind = 'r'
               and c.relname in ('owners', 'owner_credentials', 'auth_sessions', 'auth_attempts')
               and not c.relrowsecurity""")).scalars().all()
        policies = db.execute(text("""
            select tablename from pg_policies
             where tablename in ('owners', 'owner_credentials', 'auth_sessions', 'auth_attempts')""")).scalars().all()
        open_policies = db.execute(text("""
            select tablename from pg_policies
             where qual is distinct from 'false' or with_check is distinct from 'false'""")).scalars().all()
        not_definer = db.execute(text("""
            select proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace
             where n.nspname = 'public' and p.proname like 'meghna_owner%' and not p.prosecdef""")).scalars().all()
    assert unprotected == []
    assert policies == []
    assert open_policies == []
    assert not_definer == []
