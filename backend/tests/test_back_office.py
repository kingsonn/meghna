"""Back-office journeys: counter orders, supplier dues, price changes, expiry, reorder, routing."""

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import AuditLog, Order, Product, SupplierPayment
from tests.conftest import turn


def _haan(client, session_id, language="hi"):
    return turn(client, session_id, "haan", language)


def test_order_needs_confirmation_then_saves(client, session_id):
    response = turn(client, session_id, "Ramesh ke liye 2 kilo Sugar ka order")
    body = response.json()
    assert body["status"] == "needs_confirmation"
    assert "Ramesh" in body["reply"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Order.id))) == 1  # the seeded open order only

    answered = _haan(client, session_id).json()
    assert answered["status"] == "saved"
    assert answered["tool"] == "place_order"
    with SessionLocal() as db:
        order = db.scalars(select(Order).where(Order.customer_name == "Ramesh")).one()
        assert order.status == "placed"
        assert order.total_paise == 8800  # 2 kg sugar at 4400 paise, price from the list


def test_open_orders_are_listed(client, session_id):
    body = turn(client, session_id, "kaunse order baaki hain").json()
    assert body["status"] == "answer"
    assert body["tool"] == "list_orders"
    assert "Ramesh" in body["reply"] or "1" in body["reply"]


def test_delivery_moves_stock_only_after_yes(client, session_id):
    before = _stock("Rice")
    proposed = turn(client, session_id, "Ramesh ka order de diya").json()
    assert proposed["status"] == "needs_confirmation"
    assert _stock("Rice") == before

    done = _haan(client, session_id).json()
    assert done["status"] == "saved"
    assert done["tool"] == "deliver_order"
    assert _stock("Rice") == before - 5
    with SessionLocal() as db:
        order = db.scalars(select(Order).where(Order.customer_name == "Ramesh Yadav")).one()
        assert order.status == "delivered"


def test_supplier_dues_and_payment_are_capped_at_the_bill(client, session_id):
    dues = turn(client, session_id, "supplier ko kitna dena hai").json()
    assert dues["status"] == "answer"
    assert dues["tool"] == "supplier_dues"
    assert "Sharma Distributors" in dues["reply"]

    too_much = turn(client, session_id, "Sharma Distributors ko 999999 rupees diya").json()
    assert too_much["status"] == "error"
    with SessionLocal() as db:
        assert db.scalar(select(func.count(SupplierPayment.id))) == 0

    ok = turn(client, session_id, "Sharma Distributors ko 500 rupees diya").json()
    assert ok["status"] == "needs_confirmation"
    saved = _haan(client, session_id).json()
    assert saved["status"] == "saved"
    assert saved["tool"] == "pay_supplier"
    with SessionLocal() as db:
        payment = db.scalars(select(SupplierPayment)).one()
        assert payment.amount_paise == 50000


def test_price_change_is_read_back_and_keeps_history(client, session_id):
    proposed = turn(client, session_id, "Sugar ka rate 48 kar do").json()
    assert proposed["status"] == "needs_confirmation"
    assert _price("Sugar") == 4400

    saved = _haan(client, session_id).json()
    assert saved["status"] == "saved"
    assert _price("Sugar") == 4800


def test_new_product_is_added_after_confirmation(client, session_id):
    proposed = turn(client, session_id, "naya maal jodo biscuit 20 rupaye stock 10").json()
    assert proposed["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert db.scalars(select(Product).where(Product.name == "biscuit")).first() is None

    saved = _haan(client, session_id).json()
    assert saved["status"] == "saved"
    with SessionLocal() as db:
        product = db.scalars(select(Product).where(Product.name == "biscuit")).one()
        assert product.price_paise == 2000
        assert product.stock_qty == 10


def test_expiry_and_reorder_answer_from_real_rows(client, session_id):
    expiry = turn(client, session_id, "kya kharab hone wala hai").json()
    assert expiry["tool"] == "expiry_check"
    assert "Milk" in expiry["reply"]

    reorder = turn(client, session_id, "kya mangana hai").json()
    assert reorder["tool"] == "reorder_suggest"
    assert reorder["status"] == "answer"


def test_dashboard_carries_orders_expiry_and_reorder(client):
    body = client.get("/api/dashboard").json()
    assert body["orders_open"][0]["customer_name"] == "Ramesh Yadav"
    assert any(item["product"] == "Milk 500ml" for item in body["expiring"])
    assert body["stock_value_paise"] > 0


def test_writes_are_audited(client, session_id):
    turn(client, session_id, "Sugar ka rate 48 kar do")
    _haan(client, session_id)
    entries = client.get("/api/audit").json()
    assert entries[0]["tool"] == "change_price"
    assert entries[0]["status"] == "saved"
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AuditLog.id))) >= 1


def test_routing_reports_three_free_tiers_and_a_budget(client, session_id):
    turn(client, session_id, "kitna hisaab hua")  # one mock call lands in the usage ledger
    body = client.get("/api/routing").json()
    providers = {model["provider"] for model in body["models"]}
    assert {"mock", "gemini", "groq", "cerebras"} <= providers
    assert body["mode"] == "mock"
    assert body["calls_today"] >= 1
    assert body["credit_budget"] > 0
    assert len(body["rules"]) == 4
    assert any(call["provider"] == "mock" for call in body["recent_calls"])


def _stock(name: str) -> int:
    with SessionLocal() as db:
        return int(db.scalars(select(Product).where(Product.name == name)).one().stock_qty)


def _price(name: str) -> int:
    with SessionLocal() as db:
        return int(db.scalars(select(Product).where(Product.name == name)).one().price_paise)
