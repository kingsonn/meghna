"""Which shop a request belongs to.

A phone belongs to a shop only after its owner registered or logged in on it (`0020_auth.sql`,
`0021_auth_onboarding.sql`). This module answers "which shop is this phone bound to" for requests
that carry `X-Device-Id` without a session cookie — the voice socket and older clients — and it
refuses an unknown phone instead of minting a shop for it: a shop is created by a person signing
up, never by a browser that happened to open the app.
"""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Shop
from app.services.errors import ShopNotFound


def _binding(db: Session, device_id: str) -> int:
    """The shop a device is bound to, and whether it was signed out since."""
    row = db.execute(
        text("select shop_id, revoked_at from devices where device_id = :device_id"),
        {"device_id": device_id},
    ).first()
    if row is None:
        raise ShopNotFound("This phone is not registered")
    if row.revoked_at is not None:
        raise ShopNotFound("This phone was signed out")
    return int(row.shop_id)


def resolve(db: Session, device_id: str) -> Shop:
    """The shop this phone is bound to. Raises `ShopNotFound` for a phone nobody signed in."""
    shop = db.get(Shop, _binding(db, device_id))
    if shop is None:
        raise ShopNotFound("This phone is not registered")
    db.execute(
        text(
            "update devices set last_seen_at = now() "
            "where device_id = :device_id and last_seen_at < now() - interval '5 minutes'"
        ),
        {"device_id": device_id},
    )
    db.flush()
    return shop


def demo(db: Session, settings: Settings) -> Shop:
    """The shop a request with no phone and no session gets: the deployment's demo shop."""
    from app.services import shops

    return shops.get_by_slug(db, settings.demo_shop_slug)
