"""Who owns a shop, and the one language they chose for it.

The owner picks a primary language once, at the door, and it is stored on the shop. Every spoken
line of a turn comes from that choice: a microphone cannot know better than the person who said
"English, and Hindi too" while signing up. A shop with no owner — the demo shelf curl and the tests
open — has nobody to have chosen, so the screen's language stands.
"""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import Shop
from app.schemas import Language, language_of


def primary_language(db: Session, shop: Shop) -> Language | None:
    """The owner's chosen language, or None when no owner has claimed this shop."""
    claimed = db.execute(
        text("select 1 from owners where shop_id = :shop and status = 'active' limit 1"),
        {"shop": shop.id},
    ).first()
    if claimed is None:
        return None
    return language_of(shop.preferred_language)
