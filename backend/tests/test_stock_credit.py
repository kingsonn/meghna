"""Phase 3: stock, price and credit tools, their validation and their edge cases."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import CreditPayment, Customer, KhataEntry, LedgerEntry, Product, StockMovement, VoiceSession
from app.orchestrator.session_manager import SessionStore
from app.orchestrator.tools import CreditPaymentArgs, UpdateStockArgs
from app.services import customers, inventory
from app.services.errors import CreditOverpaid, InvalidQuantity
from tests.conftest import shut_the_shop, turn


def product_row(name: str) -> Product:
    with SessionLocal() as db:
        return db.scalars(select(Product).where(Product.name == name)).one()


def customer_row(name: str) -> Customer:
    with SessionLocal() as db:
        return db.scalars(select(Customer).where(Customer.name == name)).one()


def count(model) -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count(model.id))) or 0)


def movements(product_id: int) -> list[StockMovement]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(StockMovement)
                .where(StockMovement.product_id == product_id)
                .order_by(StockMovement.id)
            ).all()
        )


def open_mode(client, session_id, text: str, language: str = "hi", tool: str = "") -> dict:
    body = turn(client, session_id, text, language=language).json()
    assert body["status"] == "answer", body
    if tool:
        assert body["tool"] == tool, body
    return body


def test_check_stock_answers_from_the_database_without_writing(client, session_id):
    before_movements = count(StockMovement)
    response = turn(client, session_id, "चीनी का स्टॉक कितना है", language="hi")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "answer"
    assert body["tool"] == "check_stock"
    assert str(product_row("Sugar").stock_qty) in body["reply"]
    assert count(StockMovement) == before_movements, "a read-only tool must not write"


def test_check_stock_unknown_product_is_a_spoken_error(client, session_id):
    response = turn(client, session_id, "gold biscuit ka stock kitna hai", language="en")
    body = response.json()
    assert body["status"] == "error"
    assert body["error_code"] == "product_not_found"
    assert "gold biscuit" in body["reply"].lower()
    # The owner's words, never the English exception the service raised.
    assert "no product matched" not in body["reply"].lower(), body["reply"]


def test_ask_price_reads_the_shop_price(client, session_id):
    response = turn(client, session_id, "साबुन का दाम क्या है", language="hi")
    body = response.json()
    assert body["tool"] == "ask_price"
    assert body["status"] == "answer"
    assert "45" in body["reply"], body["reply"]
    assert body["data"]["price"]["price_paise"] == product_row("Bath Soap").price_paise


def test_receive_delivery_adds_only_after_a_spoken_yes(client, session_id):
    shut_the_shop()
    before = product_row("Sugar").stock_qty
    open_mode(client, session_id, "stock", tool="go_stock")
    proposal = turn(client, session_id, "cheeni 10 add karo", language="hi").json()
    assert proposal["status"] == "needs_confirmation", proposal
    assert proposal["tool"] == "receive_delivery"
    assert product_row("Sugar").stock_qty == before, "never write on the proposal turn"

    confirmed = turn(client, session_id, "हाँ", language="hi").json()
    assert confirmed["status"] == "saved"
    assert product_row("Sugar").stock_qty == before + 10
    last = movements(product_row("Sugar").id)[-1]
    assert last.delta == 10
    assert last.reason == "purchase"


def test_adjust_stock_counts_the_shelf_and_reads_it_back(client, session_id):
    shut_the_shop()
    open_mode(client, session_id, "stock", tool="go_stock")
    proposal = turn(client, session_id, "cheeni 40 hai", language="hi").json()
    assert proposal["status"] == "needs_confirmation", proposal
    assert proposal["tool"] == "adjust_stock"
    turn(client, session_id, "haan", language="hi")
    assert product_row("Sugar").stock_qty == 40
    assert movements(product_row("Sugar").id)[-1].reason == "adjustment"


def test_update_stock_rejects_a_negative_quantity():
    with pytest.raises(ValidationError):
        UpdateStockArgs(product_name="Sugar", quantity=-1)
    with SessionLocal() as db:
        product = db.scalars(select(Product).where(Product.name == "Sugar")).one()
        with pytest.raises(InvalidQuantity):
            inventory.set_stock(db, product, quantity=-5)
        db.rollback()


def test_credit_payment_is_refused_when_it_exceeds_the_balance(client, session_id):
    before = customer_row("Savita Devi").credit_paise
    payments_before = count(CreditPayment)
    open_mode(client, session_id, "khata", tool="open_khata")
    body = turn(client, session_id, "savita ne 5000 rupaye jama kiye", language="hi").json()
    assert body["status"] == "error"
    assert body["error_code"] == "over_credit"
    assert "1,250" in body["reply"], body["reply"]
    assert customer_row("Savita Devi").credit_paise == before
    assert count(CreditPayment) == payments_before


def test_credit_payment_reduces_the_balance_after_confirmation(client, session_id):
    before = customer_row("Savita Devi").credit_paise
    open_mode(client, session_id, "khata", tool="open_khata")
    proposal = turn(client, session_id, "savita ne 500 rupaye jama kiye", language="hi").json()
    assert proposal["status"] == "needs_confirmation"
    assert proposal["tool"] == "record_payment"
    assert customer_row("Savita Devi").credit_paise == before

    confirmed = turn(client, session_id, "हाँ", language="hi").json()
    assert confirmed["status"] == "saved"
    assert customer_row("Savita Devi").credit_paise == before - 50000
    with SessionLocal() as db:
        payment = db.scalars(select(CreditPayment).order_by(CreditPayment.id.desc())).first()
        assert payment is not None
        assert payment.amount_paise == 50000
        assert payment.customer_id == customer_row("Savita Devi").id


def test_record_payment_service_never_goes_below_zero():
    with SessionLocal() as db:
        savita = customers.require_customer(db, product_row("Sugar").shop_id, "Savita Devi")
        with pytest.raises(CreditOverpaid):
            customers.record_payment(db, shop_id=savita.shop_id, customer=savita, amount_paise=10_000_000)
        db.rollback()
        assert customers.require_customer(db, savita.shop_id, "Savita Devi").credit_paise >= 0


def test_customer_outstanding_by_name_and_shop_total(client, session_id):
    open_mode(client, session_id, "khata", tool="open_khata")

    named = turn(client, session_id, "savita ka udhaar kitna hai", language="hi").json()
    assert named["tool"] == "read_balance"
    assert named["data"]["outstanding"]["customer_name"] == "Savita Devi"
    assert named["data"]["outstanding"]["amount_paise"] == customer_row("Savita Devi").credit_paise
    assert "1,250" in named["reply"]

    summary = turn(client, session_id, "kitna udhaar hai", language="hi").json()
    assert summary["tool"] == "read_balance"
    assert summary["data"]["outstanding"]["total_paise"] == 173000
    assert summary["data"]["outstanding"]["debtors"][0]["customer_name"] == "Savita Devi"


def test_add_credit_needs_a_read_back_and_a_yes(client, session_id):
    before = customer_row("Savita Devi").credit_paise
    open_mode(client, session_id, "khata", tool="open_khata")
    proposal = turn(client, session_id, "savita ko 200 udhaar likh do", language="hi").json()
    assert proposal["status"] == "needs_confirmation", proposal
    assert proposal["tool"] == "add_credit"
    assert customer_row("Savita Devi").credit_paise == before

    saved = turn(client, session_id, "haan", language="hi").json()
    assert saved["status"] == "saved"
    assert customer_row("Savita Devi").credit_paise == before + 20000


def test_payment_amount_must_be_positive():
    with pytest.raises(ValidationError):
        CreditPaymentArgs(customer_name="Savita Devi", amount_paise=0)
    with pytest.raises(ValidationError):
        CreditPaymentArgs(customer_name="Savita Devi", amount_paise=-100)


def test_pending_intent_is_stored_in_the_sessions_table(client, session_id):
    shut_the_shop()
    open_mode(client, session_id, "stock", tool="go_stock")
    turn(client, session_id, "cheeni 10 add karo", language="hi")
    with SessionLocal() as db:
        row = db.get(VoiceSession, session_id)
        assert row is not None, "sessions must live in PostgreSQL, not process memory"
        assert row.pending["tool"] == "receive_delivery"
        assert row.language == "hi"

        # A fresh store stands in for a restart: the pending read-back is still loadable.
        state = SessionStore().get(db, session_id)
        assert state.pending is not None
        assert state.pending.tool == "receive_delivery"


def test_expired_session_is_gone(client, session_id):
    with SessionLocal() as db:
        row = db.get(VoiceSession, session_id)
        assert row is not None
        row.updated_at = datetime.now(timezone.utc) - timedelta(hours=3)
        db.commit()

    response = turn(client, session_id, "aaj ka hisaab batao", language="hi")
    assert response.status_code == 404
    with SessionLocal() as db:
        assert db.get(VoiceSession, session_id) is None


def test_a_khata_payment_needs_no_mode_opened_first(client, session_id):
    """A settlement sentence from idle is understood: the skill is the permission, not a mode wall."""
    before = customer_row("Savita Devi").credit_paise

    proposal = turn(client, session_id, "savita ne 500 rupaye jama kiye", language="hi").json()

    assert proposal["tool"] == "record_payment", proposal
    assert proposal["status"] == "needs_confirmation"
    confirmed = turn(client, session_id, "हाँ", language="hi").json()
    assert confirmed["status"] == "saved"
    assert customer_row("Savita Devi").credit_paise == before - 50000


def test_cash_short_of_the_bill_goes_on_the_named_customers_khata():
    """The owner says the cash taken and who took it; which part is on the book is arithmetic."""
    from types import SimpleNamespace

    from app.orchestrator.tools import TakePaymentArgs, _split_shortfall

    ctx = SimpleNamespace(session=None)
    split = _split_shortfall(ctx, TakePaymentArgs(cash_received_paise=20000, customer_name="Savita Devi"), 21500)
    assert split.extra_credit_paise == 1500
    assert split.cash_received_paise == 20000

    nameless = _split_shortfall(ctx, TakePaymentArgs(cash_received_paise=20000), 21500)
    assert nameless.extra_credit_paise == 0

    exact = _split_shortfall(ctx, TakePaymentArgs(cash_received_paise=21500, customer_name="Savita Devi"), 21500)
    assert exact.extra_credit_paise == 0


def test_a_khata_charge_and_a_payment_reference_the_row_they_came_from(client, session_id):
    """The ledger pair said ref_type="khata"/"credit_payment" with ref_id None ("ref=khata/None" in
    the log), so a posted line could not be followed back to the khata row that caused it."""
    open_mode(client, session_id, "khata", tool="open_khata")
    turn(client, session_id, "savita ko 200 udhaar likh do", language="hi")
    assert turn(client, session_id, "haan", language="hi").json()["status"] == "saved"
    with SessionLocal() as db:
        charge = db.scalars(
            select(KhataEntry).where(KhataEntry.entry_type == "charge").order_by(KhataEntry.id.desc())
        ).first()
        pairs = list(db.scalars(select(LedgerEntry).where(LedgerEntry.ref_type == "khata")).all())
        assert pairs and all(row.ref_id == charge.id for row in pairs)

    proposal = turn(client, session_id, "savita ne 50 rupaye jama kiye", language="hi").json()
    assert proposal["status"] == "needs_confirmation", proposal
    assert turn(client, session_id, "haan", language="hi").json()["status"] == "saved"
    with SessionLocal() as db:
        payment = db.scalars(select(CreditPayment).order_by(CreditPayment.id.desc())).first()
        pairs = list(db.scalars(select(LedgerEntry).where(LedgerEntry.ref_type == "credit_payment")).all())
        assert pairs and all(row.ref_id == payment.id for row in pairs)
