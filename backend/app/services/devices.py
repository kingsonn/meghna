"""Which shop a request belongs to, without a login.

The prototype is one shop per browser: the app mints a device id, sends it as `X-Device-Id`, and
the first request from that id gets a brand-new empty shop that walks the same first-run setup as a
real owner. Nothing else is stored per device — every product, sale, khata row and ledger entry
lives in Postgres (Supabase), keyed by the shop id.
"""

from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Device, Shop, ShopSetup


def _new_shop(db: Session, device_id: str) -> Shop:
    suffix = device_id[-8:].lower()
    shop = Shop(
        slug=f"shop-{suffix}",
        name="Meghna Kirana Store",
        owner_name="दुकानदार",
        address="",
        currency="INR",
    )
    db.add(shop)
    db.flush()
    db.add(ShopSetup(shop_id=shop.id, status="pending", items_count=0))
    return shop


def _link(db: Session, device_id: str) -> Device | None:
    return db.scalars(select(Device).where(Device.device_id == device_id)).first()


def resolve(db: Session, device_id: str) -> Shop:
    """The shop this device owns, created on its first request. Idempotent under retries.

    A cold load asks for `/api/meta` and `/api/sessions` at the same moment, so two requests can
    race the first insert and one dies on the device primary key. Only the unknown-device path
    takes a per-device transaction lock, so later requests never wait on it.
    """
    link = _link(db, device_id)
    if link is None:
        db.execute(
            text("select pg_advisory_xact_lock(hashtext(:key))"), {"key": f"device:{device_id}"}
        )
        link = _link(db, device_id)
    if link is not None:
        shop = db.get(Shop, link.shop_id)
        if shop is not None:
            link.last_seen_at = datetime.now(timezone.utc)
            return shop
        db.delete(link)
        db.flush()
    if link is not None:
        shop = db.get(Shop, link.shop_id)
        if shop is not None:
            link.last_seen_at = datetime.now(timezone.utc)
            return shop
        db.delete(link)
        db.flush()

    shop = db.scalars(select(Shop).where(Shop.slug == f"shop-{device_id[-8:].lower()}")).first()
    if shop is None:
        shop = _new_shop(db, device_id)
    db.add(Device(device_id=device_id, shop_id=shop.id))
    db.commit()
    return shop


def demo(db: Session, settings: Settings) -> Shop:
    """No device id (curl, tests, the seeded demo): the configured shop."""
    from app.services import shops

    return shops.get_by_slug(db, settings.demo_shop_slug)
