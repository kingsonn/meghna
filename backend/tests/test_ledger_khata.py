"""The book's money moves: every sale and khata payment posts a khata line and a balanced pair."""

from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.config import get_settings
from app.db import SessionLocal
from app.models import Customer, KhataEntry, LedgerEntry, Product, Shop
from app.services import customers, inventory, ledger, sales, shops
from tests.conftest import turn


def _sale_and_confirm(client, session_id, text: str) -> dict:
    """Walk the mode machine to the read-back, then say yes: a write only lands on confirmation."""
    proposal = turn(client, session_id, text).json()
    if proposal["tool"] == "start_sale":
        proposal = turn(client, session_id, "cash").json()
    if proposal["tool"] == "open_khata":
        proposal = turn(client, session_id, text).json()
    assert proposal["status"] == "needs_confirmation", proposal
    return turn(client, session_id, "haan").json()


def _customer(name: str) -> Customer:
    with SessionLocal() as db:
        return db.scalars(select(Customer).where(Customer.name == name)).one()


def _product(name: str) -> Product:
    with SessionLocal() as db:
        return db.scalars(select(Product).where(Product.name == name)).one()


def _ledger(shop_ref: str = "sale") -> list[LedgerEntry]:
    with SessionLocal() as db:
        return list(
            db.scalars(select(LedgerEntry).where(LedgerEntry.ref_type == shop_ref).order_by(LedgerEntry.id)).all()
        )


def _pair_is_balanced(rows: list[LedgerEntry]) -> bool:
    groups: dict[UUID, list[LedgerEntry]] = {}
    for row in rows:
        groups.setdefault(row.entry_group, []).append(row)
    return all(
        len(pair) == 2 and sum(r.debit_paise for r in pair) == sum(r.credit_paise for r in pair) > 0
        for pair in groups.values()
    )


def test_a_cash_sale_posts_a_balanced_pair_from_the_till_to_sales(client, session_id):
    sugar = _product("Sugar")
    confirmed = _sale_and_confirm(client, session_id, "2 किलो चीनी बेच दो")
    assert confirmed["status"] == "saved"
    total = confirmed["data"]["basket"]["total_paise"]

    rows = _ledger()
    assert len(rows) == 2
    assert _pair_is_balanced(rows)
    by_account = {row.account: row for row in rows}
    assert by_account["cash"].debit_paise == total
    assert by_account["sales"].credit_paise == total
    assert by_account["cash"].debit_paise == total == sugar.price_paise * 2


def test_a_credit_sale_charges_the_khata_and_debits_it():
    with SessionLocal() as db:
        shop = shops.get_by_slug(db, get_settings().demo_shop_slug)
        sugar = inventory.find_product(db, shop.id, "Sugar")
        customer = customers.get_or_create_customer(db, shop.id, "Ramesh Yadav")
        before = customers.outstanding_paise(db, customer)

        rows = sales.record_basket(
            db,
            shop=shop,
            lines=[(sugar, 2)],
            payment_mode="credit",
            transcript="ramesh yadav ko do kilo cheeni udhaar",
            customer=customer,
            extra_credit_paise=20000,
        )
        total = sum(row.total_paise for row in rows)

        charge = db.scalars(
            select(KhataEntry)
            .where(KhataEntry.entry_type == "charge", KhataEntry.sale_id == rows[0].sale_id)
            .order_by(KhataEntry.id.desc())
        ).all()
        assert sum(row.amount_paise for row in charge) == total + 20000
        assert any(row.sale_id == rows[0].sale_id for row in charge)
        balance = db.scalar(
            text("select balance_paise from customer_balances where customer_id = :cid"),
            {"cid": customer.id},
        )
        assert balance == before + total + 20000

        pairs = [row for row in _ledger("sale") if row.id]
        assert len(pairs) == 4 and _pair_is_balanced(pairs)
        debits = sum(row.debit_paise for row in pairs if row.account == "customer_khata")
        assert debits == total + 20000
        credits = sum(row.credit_paise for row in pairs if row.account == "sales")
        assert credits == total + 20000


def test_a_khata_payment_posts_a_payment_line_and_a_pair(client, session_id):
    before = _customer("Savita Devi").credit_paise
    confirmed = _sale_and_confirm(client, session_id, "savita devi ne 500 rupaye jama kiye")
    assert confirmed["status"] == "saved"

    with SessionLocal() as db:
        entry = db.scalars(
            select(KhataEntry).where(KhataEntry.entry_type == "payment").order_by(KhataEntry.id.desc())
        ).first()
        assert entry.amount_paise == 50000
        balance = db.scalar(
            text("select balance_paise from customer_balances where customer_id = :cid"),
            {"cid": entry.customer_id},
        )
        assert balance == before - 50000

    rows = _ledger("credit_payment")
    assert len(rows) == 2 and _pair_is_balanced(rows)
    by_account = {row.account: row for row in rows}
    assert by_account["cash"].debit_paise == 50000
    assert by_account["customer_khata"].credit_paise == 50000


def test_the_ledger_refuses_an_update_but_goes_with_its_shop(client, session_id):
    _sale_and_confirm(client, session_id, "2 किलो चीनी बेच दो")

    with SessionLocal() as db:
        with pytest.raises(DBAPIError):
            db.execute(text("update ledger_entries set memo = 'edited'"))
            db.commit()
        db.rollback()

    with SessionLocal() as db:
        shop = Shop(name="Throwaway", slug="throwaway-shop", owner_name="Test")
        db.add(shop)
        db.flush()
        db.commit()
        ledger.post(
            db,
            shop_id=shop.id,
            debit_account="cash",
            credit_account="sales",
            amount_paise=1000,
            memo="throwaway",
        )
        db.commit()
        db.delete(shop)
        db.commit()
        assert db.scalar(select(func.count(LedgerEntry.id)).where(LedgerEntry.shop_id == shop.id)) == 0


def test_every_table_denies_the_public_keys_by_default():
    # Supabase's anon/authenticated keys reach Postgres through PostgREST, so a table without RLS
    # is readable by anyone holding the public key. schema_migrations is our own bookkeeping.
    with SessionLocal() as db:
        open_tables = db.execute(
            text(
                """
                select c.relname
                  from pg_class c
                  join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public'
                   and c.relkind = 'r'
                   and not c.relrowsecurity
                   and c.relname <> 'schema_migrations'
                 order by c.relname
                """
            )
        ).scalars().all()
    assert open_tables == []
