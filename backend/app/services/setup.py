"""First-run setup: an empty shop is taught its stock before it can sell anything.

Division of labour:
  - `shop_setup` is the durable truth: pending → collecting → ready, with the count of items the
    owner put on the shelf.
  - Redis (`meghna:setup:<shop_id>`, via `app.memory`) is the agent's scratchpad: the stock lines
    it just read back, and the questions it already asked, so a restart does not repeat itself.
    Losing the scratchpad costs one repeated question, never data — the products table holds it.
  - `products` is the catalogue itself. Products are created with the opening stock the owner
    speaks, so a shop that starts empty is never sold from until it has been filled.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import cache, lexicon, messages
from app.memory import working_memory
from app.models import Product, ProductAlias, Shop, ShopSetup
from app.schemas import Language
from app.services import catalog, inventory
from app.services.errors import MeghnaError

logger = logging.getLogger(__name__)

PENDING = "pending"
COLLECTING = "collecting"
READY = "ready"

# What the owner says to mean "that is the whole shelf, let's open". Kept short on purpose: the
# model handles everything else; this only makes the last, irreversible-looking step deterministic.
# The words live in `app/lexicon/<language>.json`. "Save it" is the same instruction as "bas, khol do"
# and no lexicon carried it, so a four-item shelf was neither finished nor written when the owner said
# "bas save karo aur dukaan khol do".
_SAVE_PHRASES = frozenset({"save", "save it", "save all", "save karo", "सेव", "सेव कर", "सेव्ह", "सेव्ह कर"})
DONE_PHRASES = lexicon.done_phrases() | _SAVE_PHRASES

_UNIT_WORDS = lexicon.setup_unit_words()


class SetupNeedsStock(MeghnaError):
    """The owner asked to open the shop before telling Meghna what is on the shelf."""

    code = "setup_needs_stock"


def normalise_unit(unit: str) -> str:
    key = (unit or "").strip().lower()
    return _UNIT_WORDS.get(key, key[:12] or "pc")


def detect_finish(text: str) -> bool:
    """True when a short utterance means "the shelf is done, open the shop".

    Nine words, not six: "bas save karo aur dukaan khol do" and "सब सेव कर दो और दुकान खोल दो" are one
    instruction, and at six the owner's yes-and-save was read as a fresh stock listing.
    """
    cleaned = " ".join(text.lower().split()).strip(" .!?।,")
    if not cleaned:
        return False
    # The instruction comes last: "abhi 20 aur chahiye, baad mein daalunga, save kar do" is a save even
    # though the sentence in front of it is long.
    cleaned = " ".join(cleaned.split()[-9:])
    words = {word.strip(",.!?।;:") for word in cleaned.split()}
    cleaned = " ".join(word for word in cleaned.split() if word.strip(",.!?।;:"))
    for phrase in DONE_PHRASES:
        if (" " in phrase and phrase in cleaned) or (" " not in phrase and phrase in words):
            return True
    return False


def draft_key(shop_id: int) -> str:
    return f"meghna:setup:{shop_id}"


def product_count(db: Session, shop_id: int) -> int:
    return int(db.scalar(select(func.count(Product.id)).where(Product.shop_id == shop_id)) or 0)


def current(db: Session, shop: Shop) -> ShopSetup:
    """The setup row for this shop, created once from what the catalogue already says."""
    row = db.get(ShopSetup, shop.id)
    if row is not None:
        return row
    on_shelf = product_count(db, shop.id)
    row = ShopSetup(
        shop_id=shop.id,
        status=READY if on_shelf else PENDING,
        items_count=on_shelf,
        completed_at=None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("setup row created for shop %s: %s (%s items)", shop.slug, row.status, row.items_count)
    return row


def needs_setup(db: Session, shop: Shop) -> bool:
    """True while the shop is not ready. Cached for a minute; every setup write invalidates it."""
    return cache.setup_state.read(shop.id, lambda: current(db, shop).status != READY)


def invalidate(shop_id: int) -> None:
    """Forget the cached setup gate for this shop after any write that can change it."""
    cache.setup_state.invalidate(shop_id)


def shelf(db: Session, shop_id: int, limit: int = 20) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(Product)
        .where(Product.shop_id == shop_id, Product.is_active.is_(True))
        .order_by(Product.name)
        .limit(limit)
    )
    return [
        {"name": row.name, "quantity": row.stock_qty, "unit": row.unit, "price_paise": row.price_paise}
        for row in rows
    ]


def context(db: Session, shop: Shop, language: Language) -> dict[str, Any]:
    """What the model needs to run the setup conversation, as plain JSON."""
    from app.agent import slots  # local: the queue is the agent's, and it reads this service

    row = current(db, shop)
    items = shelf(db, shop.id)
    queue = slots.load(db, shop.id)
    return {
        "status": row.status,
        "items_count": row.items_count,
        "on_shelf": items,
        # The queue is what he is saying right now: mid-collection the shelf is empty while the
        # lines he just named wait for a price, and that is the state the planner has to answer from.
        "queued_items": slots.queued_lines(queue),
        "opening_question": messages.setup_intro(owner_name=shop.owner_name, language=language),
        "next_step": slots.pending_question(queue, language) or _next_step(row, len(items), language),
    }


def _next_step(row: ShopSetup, items: int, language: Language) -> str:
    if items == 0:
        return messages.setup_needs_stock(language)
    return messages.setup_ask_more(language)


# ---- scratchpad ---------------------------------------------------------
def draft(shop_id: int) -> dict[str, Any]:
    return working_memory().get(draft_key(shop_id)) or {"lines": [], "asked": []}


def remember_lines(shop_id: int, lines: list[dict[str, Any]]) -> dict[str, Any]:
    memory = draft(shop_id)
    kept: dict[str, dict[str, Any]] = {}
    for old in memory.get("lines", []):
        kept[" ".join(str(old["name"]).lower().split())] = old
    for line in lines:
        kept[" ".join(str(line["name"]).lower().split())] = line
    memory["lines"] = list(kept.values())
    working_memory().set(draft_key(shop_id), memory)
    return memory


def clear_draft(shop_id: int) -> None:
    working_memory().delete(draft_key(shop_id))


# ---- writes -------------------------------------------------------------
def add_stock(db: Session, shop: Shop, lines: list[dict[str, Any]], language: Language) -> list[Product]:
    """Create (or top up) each spoken item with its opening stock. One read-back covers them all."""
    added: list[Product] = []
    for line in lines:
        name = " ".join(str(line["name"]).split())[:120]
        unit = normalise_unit(str(line.get("unit") or "pc"))
        price = int(line["price_paise"])
        quantity = int(line.get("quantity") or 0)
        try:
            product = catalog.add_product(
                db,
                shop,
                name=name,
                price_paise=price,
                stock_qty=quantity,
                unit=unit,
                expires_on=catalog.suggest_expiry(name),
                name_hi=name if language == "hi" else "",
                name_mr=name if language == "mr" else "",
            )
        except Exception as exc:  # DuplicateProduct is the expected case: the shop already had it
            existing = db.scalars(
                select(Product).where(Product.shop_id == shop.id, Product.name.ilike(name))
            ).first()
            if existing is None:
                raise exc
            if quantity > 0:
                inventory.receive_stock(db, existing, quantity=quantity, note="setup: opening stock")
            if existing.price_paise != price:
                catalog.update_price(db, shop, product_query=existing.name, price_paise=price)
            db.commit()
            db.refresh(existing)
            product = existing
        alias = " ".join(str(line.get("alias") or "").split())[:80]
        if alias:
            known = db.scalars(
                select(ProductAlias).where(ProductAlias.product_id == product.id, ProductAlias.alias == alias)
            ).first()
            if known is None:
                db.add(ProductAlias(shop_id=shop.id, product_id=product.id, alias=alias))
                db.commit()
        added.append(product)
    return added


def mark_collecting(db: Session, shop: Shop, lines: list[dict[str, Any]]) -> ShopSetup:
    """Record that stock was read back and written; the shop stays open until it says it is ready."""
    row = current(db, shop)
    row.items_count = product_count(db, shop.id)
    if row.status != READY:
        row.status = COLLECTING
    db.commit()
    db.refresh(row)
    invalidate(shop.id)
    return row


def finish(db: Session, shop: Shop, language: Language) -> ShopSetup:
    row = current(db, shop)
    on_shelf = product_count(db, shop.id)
    if on_shelf == 0:
        raise SetupNeedsStock(messages.setup_needs_stock(language))
    row.status = READY
    row.items_count = on_shelf
    invalidate(shop.id)
    row.summary = "; ".join(f"{item['name']} {item['quantity']} {item['unit']}" for item in shelf(db, shop.id, 40))
    row.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    clear_draft(shop.id)
    return row
