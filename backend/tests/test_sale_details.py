"""A bill is never saved on a guess, and an abandoned bill is never resumed.

Two rules the owner relies on: the money details (payment mode, and the customer for credit) must
have been heard before anything is written, and a cart left untouched for ten minutes belongs to a
customer who walked away — the next order starts empty instead of growing it.
"""

from datetime import datetime, timedelta, timezone

from app.api import routes
from app.db import SessionLocal
from app.orchestrator.session_manager import PendingIntent
from app.orchestrator.tools import (
    BasketLineArgs,
    RecordBasketSaleArgs,
    RecordSaleArgs,
    TakePaymentArgs,
)
from app.services import devices as device_service
from app.config import get_settings


def _orchestrator():
    assert routes.orchestrator is not None
    return routes.orchestrator


def _session(client):
    with SessionLocal() as db:
        shop = device_service.demo(db, get_settings())
        session = routes.sessions.create(db, shop.id, "hi")
        routes.sessions.save(db, session)
        return session, shop.id


def test_an_unregistered_phone_gets_no_shop(client):
    """Login replaced device provisioning: a phone nobody signed up on is refused, not given a shop.

    The registered case (two owners, two shops) lives in `test_auth_onboarding.py`, where the API
    creates the shop through a real sign-up.
    """
    for device in ("test-device-alpha", "test-device-beta"):
        response = client.get("/api/meta", headers={"X-Device-Id": device})
        assert response.status_code == 401, response.text
        assert response.json()["detail"]["error"]["code"] == "auth_required"


def test_payment_mode_must_be_heard_before_a_bill_is_saved(client):
    session, _ = _session(client)
    session.remember("user", "do kilo cheeni", 12)
    args = TakePaymentArgs()

    asked = _orchestrator()._missing_payment_details(session, "take_payment", args)

    assert "UPI" in asked
    assert "उधार" not in asked  # khata is not a way to pay at the counter, so it is not offered
    assert args.payment_mode == "cash"  # untouched: the model's default never reaches the database


def test_a_heard_payment_mode_is_written_to_the_bill(client):
    session, _ = _session(client)
    session.remember("user", "do kilo cheeni", 12)
    session.remember("user", "upi se diya", 12)
    session.turn_payment = "upi"  # the money word this bill was told, kept on the bill itself
    args = TakePaymentArgs()

    assert _orchestrator()._missing_payment_details(session, "take_payment", args) is None
    assert args.payment_mode == "upi"


def test_a_payment_mode_from_the_last_bill_is_not_reused(client):
    """A "nakad" for the last customer must not pay the next one's bill."""
    session, _ = _session(client)
    session.remember("user", "nakad", 12)
    session.bill_payment = None  # that bill was saved and closed, so nothing carries over
    args = TakePaymentArgs()

    asked = _orchestrator()._missing_payment_details(session, "take_payment", args)

    assert asked is not None and "UPI" in asked
    assert args.payment_mode == "cash"


def test_credit_without_a_customer_name_is_refused(client):
    session, _ = _session(client)
    session.remember("user", "do kilo cheeni udhaar", 12)
    session.turn_payment = "credit"
    args = TakePaymentArgs(payment_mode="credit")

    asked = _orchestrator()._missing_payment_details(session, "take_payment", args)

    assert "नाम" in asked


def test_a_sale_waits_for_the_payment_mode_to_be_heard(client):
    """A plain sale is money too: without a heard mode, nothing is written and she asks."""
    session, _ = _session(client)
    session.remember("user", "do kilo cheeni", 12)
    args = RecordSaleArgs(product_name="चीनी", quantity=2)

    asked = _orchestrator()._missing_payment_details(session, "record_sale", args)

    assert "UPI" in asked
    assert args.payment_mode == "cash"


def test_a_basket_sale_takes_the_heard_mode_and_the_customer_name(client):
    session, _ = _session(client)
    session.remember("user", "do kilo cheeni aur ek doodh", 12)
    session.remember("user", "ravi ke khate mein upi", 12)
    session.turn_payment = "upi"
    args = RecordBasketSaleArgs(
        lines=[BasketLineArgs(product_name="चीनी", quantity=2)],
        customer_name="Ravi",
    )

    assert _orchestrator()._missing_payment_details(session, "record_basket_sale", args) is None
    assert args.payment_mode == "upi"


def test_abandoned_cart_is_dropped_before_the_next_order(client):
    session, _ = _session(client)
    session.cart = [{"product_id": 1, "quantity": 50, "name": "Diet Coke"}]
    session.cart_at = (datetime.now(timezone.utc) - timedelta(minutes=11)).timestamp()
    session.pending = PendingIntent(tool="take_payment", arguments={}, proposal="p1", transcript="cash")
    session.mode = "SALE"

    _orchestrator()._expire_cart(session)

    assert session.cart == []
    assert session.pending is None
    assert session.mode == "IDLE"


def test_a_fresh_cart_is_kept(client):
    session, _ = _session(client)
    session.cart = [{"product_id": 1, "quantity": 2, "name": "चीनी"}]
    session.cart_at = datetime.now(timezone.utc).timestamp()

    _orchestrator()._expire_cart(session)

    assert len(session.cart) == 1
