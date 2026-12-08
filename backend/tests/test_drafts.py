"""The durable draft: one open row per (shop, kind), correctable in place, closed on a yes."""

import pytest

from app.agent import drafts
from app.config import get_settings
from app.db import SessionLocal
from app.models import Draft, Shop


@pytest.fixture()
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture()
def shop(db):
    return db.scalars(Shop.__table__.select().with_only_columns(Shop.id).where(Shop.slug == get_settings().demo_shop_slug)).first()


def test_put_creates_then_updates_the_same_open_row(db, shop):
    first = drafts.put(db, shop, "catalog_batch", {"lines": [{"name": "cheeni", "qty_kg": 5}]})
    second = drafts.put(db, shop, "catalog_batch", {"lines": [{"name": "cheeni", "qty_kg": 8}]})

    assert first.id == second.id
    rows = db.query(Draft).filter(Draft.shop_id == shop, Draft.kind == "catalog_batch").all()
    assert len(rows) == 1, "a second put must edit the open row, not stack a new one"
    assert rows[0].payload["lines"][0]["qty_kg"] == 8
    assert rows[0].status == "open"


def test_kinds_are_independent(db, shop):
    drafts.put(db, shop, "catalog_batch", {"lines": [{"name": "aata"}]})
    drafts.put(db, shop, "supplier_order", {"lines": [{"name": "aata", "qty": 20}]})

    assert drafts.payload_for(db, shop, "catalog_batch")["lines"][0]["name"] == "aata"
    assert drafts.payload_for(db, shop, "supplier_order")["lines"][0]["qty"] == 20
    assert drafts.payload_for(db, shop, "sale") == {}


def test_mark_confirmed_closes_and_the_next_put_starts_fresh(db, shop):
    drafts.put(db, shop, "supplier_order", {"lines": [{"name": "aata", "qty": 20}]})
    closed = drafts.mark(db, shop, "supplier_order", "confirmed")

    assert closed is not None and closed.status == "confirmed"
    assert drafts.payload_for(db, shop, "supplier_order") == {}

    fresh = drafts.put(db, shop, "supplier_order", {"lines": [{"name": "cheeni", "qty": 2}]})
    assert fresh.id != closed.id


def test_mark_on_a_missing_draft_is_a_noop(db, shop):
    assert drafts.mark(db, shop, "sale", "cancelled") is None


def test_unknown_kind_is_refused(db, shop):
    with pytest.raises(ValueError):
        drafts.put(db, shop, "grocery_list", {})
