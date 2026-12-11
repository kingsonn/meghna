"""The supplier channel end to end against the real database and the real API.

No model calls: the webhook, the worker, the bill commit and the WhatsApp transport are exercised
with a fake Graph API, so these tests say what the code does, not what a model happened to answer.
"""

import hashlib
import hmac
import json

import httpx
import pytest
from sqlalchemy import select

from app.backoffice import worker
from app.config import get_settings
from app.db import SessionLocal
from app.engine import proposals as proposal_store
from app.models import (
    Draft,
    Product,
    Proposal,
    Purchase,
    PurchaseOrder,
    Shop,
    StockMovement,
    Supplier,
    SupplierInvoice,
    SupplierMessage,
)
from app.orchestrator.tools import TOOLS, AddSupplierArgs, ToolContext, UpdateStockArgs
from app.providers.whatsapp import InboundMessage, WhatsAppClient, normalize_phone
from app.services import supplier_bills, supplier_channel
from app.services.errors import SupplierNotFound
from app.services.vision import BillLine, SupplierBill

GRAPH_OK = {"messaging_product": "whatsapp", "messages": [{"id": "wamid.out.1"}]}


def demo_shop(db) -> Shop:
    return db.execute(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).scalar_one()


def a_supplier(db, shop) -> Supplier:
    shop.whatsapp_phone_number_id = shop.whatsapp_phone_number_id or "1000000001"
    supplier = db.execute(
        select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Sharma Distributors")
    ).scalar_one()
    supplier.whatsapp_phone = "9812345678"
    db.commit()
    return supplier


def fake_wa(handler=None) -> WhatsAppClient:
    transport = httpx.MockTransport(handler or (lambda request: httpx.Response(200, json=GRAPH_OK)))
    return WhatsAppClient(
        token="test-token",
        phone_number_id="1000000001",
        api_version="v23.0",
        app_secret="app-secret",
        transport=transport,
    )


def webhook_payload(*, from_phone="919812345678", text="Kal subah 10 peti bhej dunga", message_id="wamid.in.1"):
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "911000000001", "phone_number_id": "1000000001"},
                            "contacts": [{"profile": {"name": "Sharma ji"}, "wa_id": from_phone}],
                            "messages": [
                                {
                                    "from": from_phone,
                                    "id": message_id,
                                    "timestamp": "1700000000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def signed(payload: dict, secret: str = "app-secret") -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, signature


def test_normalize_phone_strips_country_code_and_refuses_short_numbers():
    assert normalize_phone("+91 98123 45678") == "9812345678"
    assert normalize_phone("9812345678") == "9812345678"
    assert normalize_phone("12345") is None
    assert normalize_phone("") is None


def test_webhook_verify_and_save_returns_the_challenge(client):
    token = get_settings().whatsapp_verify_token
    ok = client.get(
        "/api/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "12345"},
    )
    assert ok.status_code == 200
    assert ok.text == "12345"
    bad = client.get(
        "/api/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"},
    )
    assert bad.status_code == 403


def test_webhook_rejects_a_body_that_is_not_signed_by_meta(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_app_secret", "app-secret")
    payload = webhook_payload()
    raw, _ = signed(payload)
    response = client.post("/api/whatsapp/webhook", content=raw, headers={"x-hub-signature-256": "sha256=deadbeef"})
    assert response.status_code == 403
    with SessionLocal() as db:
        assert db.execute(select(SupplierMessage)).scalars().first() is None


def test_webhook_stores_the_message_once_and_ignores_strangers(client):
    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = a_supplier(db, shop)
    payload = webhook_payload()
    raw, signature = signed(payload)
    headers = {"x-hub-signature-256": signature, "content-type": "application/json"}
    first = client.post("/api/whatsapp/webhook", content=raw, headers=headers)
    again = client.post("/api/whatsapp/webhook", content=raw, headers=headers)
    assert first.status_code == 200 and first.json() == {"received": 1, "ignored": 0}
    assert again.json() == {"received": 0, "ignored": 0}

    stranger = webhook_payload(from_phone="919999999999", message_id="wamid.in.stranger")
    raw2, sig2 = signed(stranger)
    unknown = client.post("/api/whatsapp/webhook", content=raw2, headers={"x-hub-signature-256": sig2})
    assert unknown.json() == {"received": 0, "ignored": 1}

    with SessionLocal() as db:
        rows = list(db.execute(select(SupplierMessage)).scalars())
        assert len(rows) == 1
        assert rows[0].supplier_id == supplier.id
        assert rows[0].body.startswith("Kal subah")


def test_worker_turns_the_message_into_one_inbox_row(client):
    with SessionLocal() as db:
        shop = demo_shop(db)
        a_supplier(db, shop)
    raw, signature = signed(webhook_payload())
    client.post("/api/whatsapp/webhook", content=raw, headers={"x-hub-signature-256": signature})

    with SessionLocal() as db:
        result = worker.tick(db)
        assert result["seen"] >= 1 and result["failed"] == 0, result
    inbox = client.get("/api/backoffice/inbox").json()
    assert len(inbox) == 1, inbox
    assert "Sharma" in inbox[0]["prompt"]
    assert inbox[0]["action"] == "supplier_message"

    with SessionLocal() as db:
        message = db.execute(select(SupplierMessage)).scalars().one()
        assert message.status == "parsed"
        assert message.proposal_id is not None
        # A second tick must not read the same message again.
        assert worker.tick(db)["seen"] == 0


def test_an_ignored_step_finishes_the_run_and_publishes_the_event(client):
    """A workflow that says 'ignored' has still finished: the run must land in a status the table
    allows (`done`), or the checkpoint commit fails, the event stays unpublished and the same row
    is claimed again forever (the workflow_runs check constraint has no `ignored`)."""
    from app.models import Event, WorkflowRun

    with SessionLocal() as db:
        shop = demo_shop(db)
        db.add(Event(shop_id=shop.id, event_type="supplier_message", payload={"message_id": 999999}))
        db.commit()

    with SessionLocal() as db:
        result = worker.tick(db)
        assert result["seen"] == 1 and result["failed"] == 0, result
        run = db.scalars(select(WorkflowRun)).one()
        assert run.status == "done"  # an `ignored` status used to raise CheckViolation here
        assert run.step == "ignored"
        assert db.get(Event, run.event_id).published_at is not None

    with SessionLocal() as db:
        assert worker.tick(db)["seen"] == 0, "the event must not be claimed again"


def test_an_order_is_sent_over_whatsapp_and_recorded(client, monkeypatch):
    """WhatsApp is kept for a later move back: opted in, one confirmed order still leaves as a message."""
    monkeypatch.setattr(get_settings(), "supplier_channel", "whatsapp")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=GRAPH_OK)

    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = a_supplier(db, shop)
        product = db.execute(select(Product).where(Product.shop_id == shop.id)).scalars().first()
        order = supplier_channel_purchase_order(db, shop, supplier, product)
        supplier_channel.dispatch_order(db, shop=shop, order=order, client=fake_wa(handler))
        db.refresh(order)
        assert order.dispatch_status == "sent"
        assert order.whatsapp_message_id == "wamid.out.1"
        outbound = db.execute(
            select(SupplierMessage).where(SupplierMessage.direction == "out")
        ).scalars().one()
        assert outbound.status == "sent"
        assert "order" in outbound.body.lower()
    assert captured["path"].endswith("/1000000001/messages")
    assert captured["body"]["to"] == "919812345678"
    assert "10" in captured["body"]["text"]["body"]


def test_an_unconfigured_number_records_instead_of_failing(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "supplier_channel", "whatsapp")
    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = a_supplier(db, shop)
        supplier.whatsapp_phone = None
        db.commit()
        product = db.execute(select(Product).where(Product.shop_id == shop.id)).scalars().first()
        order = supplier_channel_purchase_order(db, shop, supplier, product)
        client_off = WhatsAppClient(token="", phone_number_id="", transport=httpx.MockTransport(lambda r: httpx.Response(500)))
        supplier_channel.dispatch_order(db, shop=shop, order=order, client=client_off)
        db.refresh(order)
        assert order.dispatch_status == "skipped"


def test_a_supplier_order_leaves_as_one_email_to_the_configured_inbox(client, monkeypatch):
    """The default channel is email: one message, the shop's whole order, to the one order inbox."""
    from app.services import mailer

    sent: list = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent.append({"host": host, "port": port})

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            sent[-1]["tls"] = True

        def login(self, user, password):
            sent[-1]["login"] = user

        def send_message(self, message):
            sent[-1]["message"] = message

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_username", "shop@example.com")
    monkeypatch.setattr(settings, "smtp_password", "app-password")
    monkeypatch.setattr(settings, "supplier_order_email", "orders@example.com")

    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = a_supplier(db, shop)
        product = db.execute(select(Product).where(Product.shop_id == shop.id)).scalars().first()
        order = supplier_channel_purchase_order(db, shop, supplier, product)
        supplier_channel.dispatch_order(db, shop=shop, order=order)
        db.refresh(order)
        assert order.dispatch_status == "sent" and order.sent_at is not None

    assert sent[0]["host"] == "smtp.example.com" and sent[0]["port"] == settings.smtp_port
    assert sent[0]["tls"] is True and sent[0]["login"] == "shop@example.com"
    message = sent[0]["message"]
    assert message["To"] == "orders@example.com"
    assert str(order.id) in message["Subject"]
    body = message.get_content()
    assert supplier.name in body and product.name in body and "10" in body


def test_with_no_smtp_host_the_order_is_written_to_the_log_not_lost(client, monkeypatch, caplog):
    """A host with no mail credentials yet loses no order: the whole message is in the log, marked logged."""
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "supplier_order_email", "orders@example.com")

    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = a_supplier(db, shop)
        product = db.execute(select(Product).where(Product.shop_id == shop.id)).scalars().first()
        order = supplier_channel_purchase_order(db, shop, supplier, product)
        with caplog.at_level("INFO"):
            supplier_channel.dispatch_order(db, shop=shop, order=order)
        db.refresh(order)
        assert order.dispatch_status == "logged"
    line = "\n".join(record.getMessage() for record in caplog.records)
    assert f"order={order.id}" in line and supplier.name in line and product.name in line


def supplier_channel_purchase_order(db, shop, supplier, product) -> PurchaseOrder:
    from app.services import supplier_orders

    return supplier_orders.create_draft(
        db, shop, supplier=supplier, lines=[(product, 10, 0)], note="test order"
    )


def _bill() -> SupplierBill:
    return SupplierBill(
        supplier_name="Sharma Distributors",
        items=[
            BillLine(product_name="Salt", quantity=12, unit_cost_paise=2200),
            BillLine(product_name="Atta", quantity=4, unit_cost_paise=21500),
        ],
        total_paise=12 * 2200 + 4 * 21500,
    )


def test_a_bill_becomes_stock_one_ledger_pair_and_a_supplier_rate(client):
    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Sharma Distributors")
        ).scalar_one()
        invoice = supplier_bills.store_invoice(db, shop=shop, supplier=supplier, scan=_bill())
        lines = supplier_bills.annotate(db, invoice)
        assert len(lines) == 2 and all(line["product_id"] for line in lines)
        before = {
            line["product_id"]: db.get(Product, line["product_id"]).stock_qty for line in lines
        }
        purchases_before = db.execute(select(Purchase).where(Purchase.shop_id == shop.id)).scalars().all()
        result = supplier_bills.commit(db, shop=shop, supplier=supplier, invoice=invoice, lines=lines)
        assert result["total_paise"] == 12 * 2200 + 4 * 21500

        db.refresh(invoice)
        assert invoice.status == "received"
        for line in lines:
            product = db.get(Product, line["product_id"])
            assert product.stock_qty == before[line["product_id"]] + line["quantity"]
        purchases_after = db.execute(select(Purchase).where(Purchase.shop_id == shop.id)).scalars().all()
        assert len(purchases_after) == len(purchases_before) + 1

        from app.models import LedgerEntry

        pair = db.execute(
            select(LedgerEntry).where(LedgerEntry.ref_type == "supplier_invoice", LedgerEntry.ref_id == invoice.id)
        ).scalars().all()
        assert len(pair) == 2
        assert {row.account for row in pair} == {"purchases", "supplier_khata"}
        assert sum(row.debit_paise for row in pair) == sum(row.credit_paise for row in pair) > 0

        # The bill's rate is now this supplier's rate for that product.
        from app.models import SupplierProduct

        rate = db.execute(
            select(SupplierProduct).where(
                SupplierProduct.supplier_id == supplier.id,
                SupplierProduct.product_id == lines[0]["product_id"],
            )
        ).scalar_one()
        assert rate.usual_price_paise == lines[0]["unit_cost_paise"]


def test_a_delivery_is_not_entered_twice(client):
    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Sharma Distributors")
        ).scalar_one()
        before = len(db.execute(select(StockMovement).where(StockMovement.reason == "purchase")).scalars().all())
        invoice = supplier_bills.store_invoice(db, shop=shop, supplier=supplier, scan=_bill())
        lines = supplier_bills.annotate(db, invoice)
        supplier_bills.commit(db, shop=shop, supplier=supplier, invoice=invoice, lines=lines)
        with pytest.raises(Exception):
            supplier_bills.commit(db, shop=shop, supplier=supplier, invoice=invoice, lines=lines)
        after = db.execute(
            select(StockMovement).where(StockMovement.reason == "purchase")
        ).scalars().all()
        assert len(after) == before + 2


def test_add_supplier_refuses_a_number_that_is_not_ten_digits(client):
    with SessionLocal() as db:
        shop = demo_shop(db)
        ctx = ToolContext(db=db, shop=shop, language="hi", transcript="naya supplier")
        asked = TOOLS["add_supplier"].run(ctx, AddSupplierArgs(name="New Bhai", phone="12345", notes=""))
        assert asked.status == "answer"
        assert "10" in asked.reply
        assert db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "New Bhai")
        ).scalars().first() is None
        draft = db.execute(select(Draft).where(Draft.shop_id == shop.id, Draft.kind == "add_supplier")).scalars().first()
        assert draft is not None and draft.payload["name"] == "New Bhai"

        result = TOOLS["add_supplier"].run(ctx, AddSupplierArgs(name="New Bhai", phone="+91 90000 11111", notes=""))
        assert result.status == "saved"
        created = db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "New Bhai")
        ).scalar_one()
        assert created.whatsapp_phone == "9000011111"


def test_a_new_item_waits_for_its_retail_price(client):
    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Sharma Distributors")
        ).scalar_one()
        bill = SupplierBill(
            items=[BillLine(product_name="Gulab Jamun Tin 1kg", quantity=3, unit_cost_paise=18000)],
            total_paise=54000,
        )
        invoice = supplier_bills.store_invoice(db, shop=shop, supplier=supplier, scan=bill)
        lines = supplier_bills.annotate(db, invoice)
        assert lines[0]["product_id"] is None
        with pytest.raises(supplier_bills.RetailPriceNeeded):
            supplier_bills.commit(db, shop=shop, supplier=supplier, invoice=invoice, lines=lines)
        assert db.execute(select(SupplierInvoice).where(SupplierInvoice.id == invoice.id)).scalar_one().status == "awaiting_delivery"

        product = supplier_bills.create_new_product(
            db, shop, name="Gulab Jamun Tin 1kg", retail_price_paise=22000
        )
        lines[0]["product_id"] = product.id
        invoice.items = lines
        db.commit()
        supplier_bills.commit(db, shop=shop, supplier=supplier, invoice=invoice, lines=lines)
        db.refresh(product)
        assert product.price_paise == 22000
        assert product.stock_qty == 3


def test_an_order_for_the_named_supplier_keeps_every_line_on_that_supplier(client):
    from app.models import SupplierProduct
    from app.orchestrator.tools import DraftOrderArgs

    with SessionLocal() as db:
        shop = demo_shop(db)
        sharma = db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Sharma Distributors")
        ).scalar_one()
        other = db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Gokhale Wholesale")
        ).scalar_one()
        sugar = Product(shop_id=shop.id, name="Named Order Sugar 1kg", price_paise=5500, stock_qty=10)
        tea = Product(shop_id=shop.id, name="Named Order Tea 250g", price_paise=14000, stock_qty=6)
        db.add_all([sugar, tea])
        db.commit()
        db.add_all(
            [
                SupplierProduct(shop_id=shop.id, supplier_id=other.id, product_id=sugar.id, usual_price_paise=4400),
                SupplierProduct(shop_id=shop.id, supplier_id=sharma.id, product_id=sugar.id, usual_price_paise=4600),
                SupplierProduct(shop_id=shop.id, supplier_id=sharma.id, product_id=tea.id, usual_price_paise=12000),
            ]
        )
        db.commit()
        ctx = ToolContext(db=db, shop=shop, language="hi", transcript="शर्मा से चीनी और चायपत्ती मंगाओ")
        result = TOOLS["draft_order"].run(
            ctx,
            DraftOrderArgs(
                supplier_name="Sharma",
                items=[
                    {"product_name": "Named Order Sugar 1kg", "quantity": 20},
                    {"product_name": "Named Order Tea 250g", "quantity": 5},
                ],
            ),
        )
        assert result.status != "error"
        lines = result.data["lines"]
        assert [line["supplier_id"] for line in lines] == [sharma.id, sharma.id]
        assert [line["unit_price_paise"] for line in lines] == [4600, 12000]
        assert result.data["total_paise"] == 20 * 4600 + 5 * 12000
        assert "Sharma" in result.reply


def test_a_bill_photo_waits_for_the_goods_and_lands_in_the_inbox(client, monkeypatch):
    from app.backoffice import workflows
    from app.services import vision as vision_service

    class FakeClient:
        def fetch_media(self, media_id, *, max_bytes):
            assert media_id == "media.1"
            return b"\xff\xd8jpeg", "image/jpeg"

    monkeypatch.setattr(workflows, "_client", lambda: FakeClient())
    monkeypatch.setattr(vision_service, "scan", lambda *args, **kwargs: _bill())

    with SessionLocal() as db:
        shop = demo_shop(db)
        a_supplier(db, shop)
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "911000000001", "phone_number_id": "1000000001"},
                            "contacts": [{"profile": {"name": "Sharma ji"}, "wa_id": "919812345678"}],
                            "messages": [
                                {
                                    "from": "919812345678",
                                    "id": "wamid.bill.1",
                                    "timestamp": "1700000001",
                                    "type": "image",
                                    "image": {"id": "media.1", "mime_type": "image/jpeg", "caption": "aaj ka bill"},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    raw, signature = signed(payload)
    assert client.post("/api/whatsapp/webhook", content=raw, headers={"x-hub-signature-256": signature}).json() == {
        "received": 1,
        "ignored": 0,
    }
    with SessionLocal() as db:
        assert worker.tick(db)["failed"] == 0
    with SessionLocal() as db:
        invoice = db.execute(select(SupplierInvoice)).scalars().one()
        assert invoice.status == "awaiting_delivery"
        assert len(invoice.items) == 2
        message = db.execute(select(SupplierMessage)).scalars().one()
        assert message.status == "parsed" and message.invoice_id == invoice.id
    inbox = client.get("/api/backoffice/inbox").json()
    assert inbox[0]["action"] == "supplier_bill"
    assert "bill" in inbox[0]["prompt"].lower()


def test_a_supplier_named_with_a_word_of_address_still_matches(client):
    """'Sharma ji' is how the owner says 'Sharma Distributors'; a shared word names one, two is a question."""
    from app.config import get_settings as settings
    from app.models import Shop

    with SessionLocal() as db:
        shop = db.execute(select(Shop).where(Shop.slug == settings().demo_shop_slug)).scalars().one()
        found = supplier_channel.match_supplier(db, shop.id, "Sharma ji")
        assert "Sharma" in found.name
        db.add(Supplier(shop_id=shop.id, name="Sharma Traders", phone="9811111112"))
        db.commit()
        with pytest.raises(SupplierNotFound):
            supplier_channel.match_supplier(db, shop.id, "Sharma ji")


def test_a_supplier_named_in_the_other_script_is_the_same_supplier(client):
    """ "शर्मा जी" is "Sharma Distributors" said in Devanagari: the letters that survive both spellings name her."""
    from app.services.supplier_channel import match_supplier

    with SessionLocal() as db:
        shop = demo_shop(db)
        supplier = db.execute(
            select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Sharma Distributors")
        ).scalar_one()

        assert match_supplier(db, shop.id, "शर्मा जी").id == supplier.id
        assert match_supplier(db, shop.id, "शर्मा जी से माल आया").id == supplier.id


def test_a_name_two_suppliers_share_in_another_script_is_a_question(client):
    """Two suppliers whose names key alike must not be guessed between: the owner is asked."""
    from app.services.errors import SupplierNotFound
    from app.services.supplier_channel import match_supplier

    with SessionLocal() as db:
        shop = demo_shop(db)
        db.add(Supplier(shop_id=shop.id, name="Sharma Traders", phone="9822033446"))
        db.commit()

        with pytest.raises(SupplierNotFound):
            match_supplier(db, shop.id, "शर्मा जी")
