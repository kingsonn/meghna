"""Inventory service: product lookup and stock reads. All matching is deterministic."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Inventory, Product, StockMovement
from app.schemas import ProductOut
from app.services.errors import InsufficientStock, InvalidQuantity, ProductNotFound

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


def _query_terms(query: str) -> set[str]:
    terms: set[str] = set()
    for word in normalise(query).split():
        terms.add(word)
        terms.update(SPELLING_ALIASES.get(word, ()))
    return terms


def _score(product: Product, query: str, terms: set[str]) -> int:
    haystacks = (normalise(product.name), normalise(product.name_hi), normalise(product.name_mr))
    if any(normalise(query) in hay for hay in haystacks if hay):
        return 100
    score = 0
    for hay in haystacks:
        hay_words = set(hay.split())
        for term in terms:
            if term in hay_words:
                score += 10
            elif term and term in hay:
                score += 5
    return score


def get_product(db: Session, shop_id: int, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None or product.shop_id != shop_id:
        raise ProductNotFound(f"Product {product_id} is not on this shop's list")
    return product


def find_product(db: Session, shop_id: int, query: str, *, active_only: bool = True) -> Product:
    """Resolve a spoken product phrase to one product. Raises ProductNotFound if nothing matches."""
    statement = select(Product).where(Product.shop_id == shop_id)
    if active_only:
        statement = statement.where(Product.is_active.is_(True))
    products = list(db.scalars(statement))
    terms = _query_terms(query)
    scored = [(_score(product, query, terms), product) for product in products]
    best_score = max((score for score, _ in scored), default=0)
    if best_score <= 0:
        raise ProductNotFound(f"No product matched '{query}'")
    winners = [product for score, product in scored if score == best_score]
    if len(winners) > 1:
        names = ", ".join(sorted(product.name for product in winners))
        raise ProductNotFound(f"'{query}' is ambiguous between: {names}")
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
            f"{product.name} has {row.qty_on_hand} {product.unit} in stock; cannot remove {abs(delta)}"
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
