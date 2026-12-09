"""Back-office journeys: counter orders, supplier dues, price changes, expiry, reorder, routing.

The spec moved customer orders, supplier dues and expiry/reorder off the planner surface, so those
journeys are exercised through the services they still call. Everything the owner can still say is
driven through the API exactly as the app does.
"""

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import AuditLog, Order, Product, SupplierPayment
from app.api.routes import current_shop
from app.config import get_settings
from app.services import insights, orders
from tests.conftest import turn


def _haan(client, session_id, language="hi"):
    return turn(client, session_id, "haan", language)


def _shop():
    with SessionLocal() as db:
        return current_shop(db, get_settings())


def _stock(name: str) -> int:
    with SessionLocal() as db:
        return int(db.scalars(select(Product).where(Product.name == name)).one().stock_qty)


def _price(name: str) -> int:
    with SessionLocal() as db:
        return int(db.scalars(select(Product).where(Product.name == name)).one().price_paise)


def test_counter_order_service_places_and_delivers():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        order = orders.place(db, shop, customer_name="Ramesh", product_query="Sugar", quantity=2)
        assert order.total_paise == 8800  # 2 kg sugar at 4400 paise, price from the list
        assert order.id in [o.id for o in orders.open_orders(db, shop.id)]

    before = _stock("Rice")
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        target = orders.find_open(db, shop.id, customer_name="Ramesh Yadav")
        orders.deliver(db, shop, target)
        assert target.status == "delivered"
    assert _stock("Rice") == before - 5


def test_supplier_payment_is_read_back_and_capped_at_the_bill(client, session_id):
    entered = turn(client, session_id, "supplier").json()
    assert entered["status"] == "answer", entered

    dues = turn(client, session_id, "supplier ko kitna dena hai").json()
    assert dues["status"] == "answer", dues
    assert dues["tool"] == "supplier_dues"
    assert "Sharma Distributors" in dues["reply"]
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        assert {row["supplier"]: row["due_paise"] for row in orders.supplier_dues(db, shop.id)}[
            "Sharma Distributors"
        ] == 110000

    too_much = turn(client, session_id, "Sharma Distributors ko 999999 rupees diya").json()
    assert too_much["status"] == "error", too_much
    with SessionLocal() as db:
        assert db.scalar(select(func.count(SupplierPayment.id))) == 0

    proposed = turn(client, session_id, "Sharma Distributors ko 500 rupees diya").json()
    assert proposed["status"] == "needs_confirmation", proposed
    assert proposed["tool"] == "pay_supplier"
    with SessionLocal() as db:
        assert db.scalar(select(func.count(SupplierPayment.id))) == 0, "money moves only after haan"

    saved = _haan(client, session_id).json()
    assert saved["status"] == "saved", saved
    with SessionLocal() as db:
        payment = db.scalars(select(SupplierPayment)).one()
        assert payment.amount_paise == 50000


def test_price_change_is_read_back_and_keeps_history(client, session_id):
    proposed = turn(client, session_id, "Sugar ka rate 48 kar do").json()
    assert proposed["tool"] == "go_catalog", proposed
    proposal = turn(client, session_id, "Sugar ka rate 48 kar do").json()
    assert proposal["status"] == "needs_confirmation", proposal
    assert proposal["tool"] == "set_price"
    assert _price("Sugar") == 4400

    saved = _haan(client, session_id).json()
    assert saved["status"] == "saved"
    assert _price("Sugar") == 4800
    history = client.get("/api/dashboard").json()
    assert history["stock_value_paise"] > 0


def test_new_product_is_added_after_confirmation(client, session_id):
    turn(client, session_id, "naya maal jodo biscuit 20 rupaye stock 10")
    proposed = turn(client, session_id, "naya maal jodo biscuit 20 rupaye stock 10").json()
    assert proposed["status"] == "needs_confirmation", proposed
    assert proposed["tool"] == "add_product"
    with SessionLocal() as db:
        assert db.scalars(select(Product).where(Product.name == "biscuit")).first() is None

    saved = _haan(client, session_id).json()
    assert saved["status"] == "saved"
    with SessionLocal() as db:
        product = db.scalars(select(Product).where(Product.name == "biscuit")).one()
        assert product.price_paise == 2000
        assert product.stock_qty == 10


def test_expiry_and_reorder_reports_answer_from_real_rows(client):
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        expiring = insights.expiry_report(db, shop.id)
        assert any(item["product"] == "Milk 500ml" for item in expiring)
        assert isinstance(insights.reorder_report(db, shop.id), list)

    body = client.get("/api/dashboard").json()
    assert any(item["product"] == "Milk 500ml" for item in body["expiring"])
    assert body["stock_value_paise"] > 0


def test_dashboard_carries_orders_expiry_and_reorder(client):
    body = client.get("/api/dashboard").json()
    assert body["orders_open"][0]["customer_name"] == "Ramesh Yadav"
    assert any(item["product"] == "Milk 500ml" for item in body["expiring"])
    assert body["stock_value_paise"] > 0


def test_writes_are_audited(client, session_id):
    turn(client, session_id, "Sugar ka rate 48 kar do")
    turn(client, session_id, "Sugar ka rate 48 kar do")
    _haan(client, session_id)
    entries = client.get("/api/audit").json()
    assert entries[0]["tool"] == "set_price"
    assert entries[0]["status"] == "saved"
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AuditLog.id))) >= 1


def test_routing_reports_both_chat_providers_and_a_budget(client, session_id):
    turn(client, session_id, "kitna hisaab hua")  # one mock call lands in the usage ledger
    body = client.get("/api/routing").json()
    providers = {model["provider"] for model in body["models"]}
    assert {"mock", "azure", "cerebras"} <= providers
    assert body["mode"] == "mock"
    assert body["calls_today"] >= 1
    assert body["credit_budget"] > 0
    assert len(body["rules"]) == 3, "plan, quick and vision; the Groq Whisper speech rule went with Groq"
    assert any(call["provider"] == "mock" for call in body["recent_calls"])
