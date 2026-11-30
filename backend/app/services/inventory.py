"""Inventory service: product lookup and stock reads. All matching is deterministic."""

import difflib
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Inventory, Product, ProductAlias, StockMovement
from app.schemas import ProductOut
from app.services.errors import AmbiguousProduct, InsufficientStock, InvalidQuantity, ProductNotFound

# How close a spoken word must be to a word in a product's name before it counts as the same word
# ("biscut" -> "biscuits"). Every spoken word must land somewhere: a phrase that only half matches
# a product is not that product, which is what stops "gold biscuit" becoming Parle-G.
WORD_MATCH_RATIO = 0.8

# Spelling expansions for the romanised Hindi/Marathi a shop worker actually types or says.
# Phase 2 replaces this with model-side entity resolution against the product list.
SPELLING_ALIASES: dict[str, tuple[str, ...]] = {
    "cheeni": ("chini", "sugar", "चीनी", "साखर", "shakkar", "sakhar"),
    "chini": ("cheeni", "sugar", "चीनी", "साखर"),
    "sugar": ("cheeni", "chini", "चीनी", "साखर"),
    "atta": ("aata", "flour", "आटा", "कणिक"),
    "aata": ("atta", "flour", "आटा"),
    "flour": ("atta", "aata", "आटा"),
    "sabun": ("saboon", "soap", "साबुन"),
    "saboon": ("sabun", "soap", "साबुन"),
    "soap": ("sabun", "saboon", "साबुन"),
    "doodh": ("dudh", "milk", "दूध"),
    "dudh": ("doodh", "milk", "दूध"),
    "milk": ("doodh", "dudh", "दूध"),
    "chai": ("tea", "patti", "चाय", "चहा", "चायपत्ती"),
    "patti": ("chai", "tea", "चायपत्ती"),
    "tea": ("chai", "patti", "चायपत्ती", "चहा"),
    "tel": ("oil", "तेल"),
    "oil": ("tel", "तेल"),
    "chawal": ("rice", "चावल", "तांदूळ"),
    "rice": ("chawal", "चावल", "तांदूळ"),
    "namak": ("salt", "नमक", "मीठ"),
    "salt": ("namak", "नमक", "मीठ"),
    "dal": ("daal", "दाल", "डाळ"),
    "daal": ("dal", "दाल", "डाळ"),
}

_WORD_RE = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)


def normalise(text: str) -> str:
    return " ".join(_WORD_RE.findall(text.lower()))


def _query_words(query: str) -> list[str]:
    return normalise(query).split()


def _word_options(word: str) -> tuple[str, ...]:
    """The word itself plus the romanised/Hindi spellings that mean the same thing."""
    return (word,) + SPELLING_ALIASES.get(word, ())


def _same_word(spoken: str, written: str) -> bool:
    if spoken == written:
        return True
    if min(len(spoken), len(written)) < 4 or abs(len(spoken) - len(written)) > 2:
        return False
    return difflib.SequenceMatcher(None, spoken, written).ratio() >= WORD_MATCH_RATIO


def _covers(words: list[str], key: str) -> bool:
    """True when every spoken word has a home among the words of this name or alias."""
    key_words = normalise(key).split()
    if not key_words:
        return False
    return all(
        any(_same_word(option, written) for option in _word_options(word) for written in key_words)
        for word in words
    )


def get_product(db: Session, shop_id: int, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None or product.shop_id != shop_id:
        raise ProductNotFound(f"Product {product_id} is not on this shop's list")
    return product


def _exact_matches(db: Session, shop_id: int, query: str, products: list[Product]) -> list[Product]:
    """A name, a Hindi/Marathi name or a stored alias that is exactly what the owner said."""
    wanted = normalise(query)
    if not wanted:
        return []
    found = [
        product
        for product in products
        if wanted in {normalise(product.name), normalise(product.name_hi), normalise(product.name_mr)}
    ]
    if found:
        return found
    aliases = db.execute(
        select(ProductAlias.product_id).where(
            ProductAlias.shop_id == shop_id, func.lower(func.btrim(ProductAlias.alias)) == wanted
        )
    ).scalars()
    alias_ids = set(aliases)
    return [product for product in products if product.id in alias_ids]


def _aliases(db: Session, shop_id: int) -> dict[int, list[str]]:
    """Every stored alias, grouped by the product it belongs to."""
    grouped: dict[int, list[str]] = {}
    for product_id, alias in db.execute(
        select(ProductAlias.product_id, ProductAlias.alias).where(ProductAlias.shop_id == shop_id)
    ).all():
        if alias and alias.strip():
            grouped.setdefault(product_id, []).append(alias)
    return grouped


def _specificity(product: Product, words: list[str], aliases: list[str]) -> int | None:
    """How tightly a product answers the spoken words: None if it does not answer all of them.

    Higher is better. Covering the words with the fewest extra words in the name wins, so "chawal"
    picks Rice over Basmati Rice, while "basmati chawal" can only be Basmati Rice.
    """
    best: int | None = None
    for key in (product.name, product.name_hi, product.name_mr, *aliases):
        if not key or not _covers(words, key):
            continue
        # One point per spoken word covered, minus the extra words in the key.
        score = len(words) * 100 - len(normalise(key).split())
        best = score if best is None else max(best, score)
    return best


def find_product(db: Session, shop_id: int, query: str, *, active_only: bool = True) -> Product:
    """Resolve a spoken product phrase to one product.

    Exact name or alias first, then the product whose name or alias accounts for every spoken word
    (spelling expansions and one-letter slips allowed), preferring the tightest name. When two
    products answer equally well it asks (AmbiguousProduct) rather than guessing, and a phrase that
    only partly names a product raises ProductNotFound instead of picking the nearest shelf.
    """
    statement = select(Product).where(Product.shop_id == shop_id)
    if active_only:
        statement = statement.where(Product.is_active.is_(True))
    products = list(db.scalars(statement))
    if not products:
        raise ProductNotFound(f"No product matched '{query}'", query=query)

    exact = _exact_matches(db, shop_id, query, products)
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise AmbiguousProduct(query, sorted(product.name for product in exact))

    words = _query_words(query)
    aliases = _aliases(db, shop_id)
    scored = [
        (score, product)
        for product in products
        if (score := _specificity(product, words, aliases.get(product.id, []))) is not None
    ]
    if not scored:
        raise ProductNotFound(f"No product matched '{query}'", query=query)
    best = max(score for score, _ in scored)
    winners = [product for score, product in scored if score == best]
    if len(winners) > 1:
        raise AmbiguousProduct(query, sorted(product.name for product in winners))
    return winners[0]


def list_products(db: Session, shop_id: int) -> list[ProductOut]:
    rows = db.scalars(
        select(Product).where(Product.shop_id == shop_id, Product.is_active.is_(True)).order_by(Product.name)
    )
    return [
        ProductOut(
            id=row.id,
            name=row.name,
            name_hi=getattr(row, "name_hi", "") or "",
            name_mr=getattr(row, "name_mr", "") or "",
            unit=row.unit,
            price_paise=row.price_paise,
            stock_qty=row.stock_qty,
            is_active=row.is_active,
            expires_on=row.expires_on.isoformat() if row.expires_on else None,
        )
        for row in rows
    ]


def stock_of(product: Product) -> int:
    return product.stock_qty


def _inventory_row(db: Session, product: Product) -> Inventory:
    row = db.get(Inventory, product.id)
    if row is None:
        row = Inventory(product_id=product.id, shop_id=product.shop_id, qty_on_hand=0)
        db.add(row)
        db.flush()
    return row


def record_stock(
    db: Session,
    product: Product,
    *,
    delta: int,
    reason: str,
    note: str = "",
) -> StockMovement:
    """The only code path that changes stock. Writes the movement row that explains the balance."""
    if reason not in ("sale", "purchase", "adjustment"):
        raise InvalidQuantity(f"Unknown stock reason '{reason}'")
    if delta == 0:
        raise InvalidQuantity("Stock change must not be zero")
    row = _inventory_row(db, product)
    new_level = row.qty_on_hand + delta
    if new_level < 0:
        raise InsufficientStock(
            f"{product.name} has {row.qty_on_hand} {product.unit} in stock; cannot remove {abs(delta)}",
            item=product.name,
            have=row.qty_on_hand,
            want=abs(delta),
            unit=product.unit,
        )
    row.qty_on_hand = new_level
    movement = StockMovement(
        shop_id=product.shop_id,
        product_id=product.id,
        delta=delta,
        reason=reason,
        note=note,
    )
    db.add(movement)
    db.flush()
    db.expire(product, ["stock_qty"])
    return movement


def set_stock(db: Session, product: Product, *, quantity: int, note: str = "") -> StockMovement | None:
    """Set an absolute stock level (a physical count). Returns None when the level is unchanged."""
    if quantity < 0:
        raise InvalidQuantity("Stock cannot be negative")
    delta = quantity - _inventory_row(db, product).qty_on_hand
    if delta == 0:
        return None
    return record_stock(db, product, delta=delta, reason="adjustment", note=note)


def receive_stock(db: Session, product: Product, *, quantity: int, note: str = "") -> StockMovement:
    """Add newly received stock (a supplier delivery)."""
    if quantity <= 0:
        raise InvalidQuantity("Received quantity must be greater than zero")
    return record_stock(db, product, delta=quantity, reason="purchase", note=note)
