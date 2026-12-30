"""Typed tool registry. A model can only name a tool that lives here, with arguments validated here."""

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import formatting, messages, spoken
from app.agent import slots
from app.config import get_settings
from app.models import (
    Product,
    ProductAlias,
    PurchaseOrder,
    Shop,
    Supplier,
    SupplierInvoice,
    SupplierProduct,
)
from app.providers.whatsapp import normalize_phone
from app.schemas import Language
from app.services import (
    analytics,
    catalog,
    customers,
    insights,
    inventory,
    ledger,
    lifecycle,
    notes,
    orders as order_service,
    purchases,
    sales,
    setup,
    shops,
    supplier_bills,
    supplier_channel,
    units,
)
from app.services.errors import (
    AmbiguousProduct,
    CashShort,
    CatalogueLocked,
    CreditOverpaid,
    CustomerRequired,
    InsufficientStock,
    InvalidQuantity,
    MeghnaError,
    ProductNotFound,
    ShopClosed,
    SupplierNotFound,
    SupplierOverpaid,
)
from app.services.setup import SetupNeedsStock

logger = logging.getLogger(__name__)

LOW_STOCK_THRESHOLD = 5

# A shelf name is a word or four ("Tata Sampann Poha", "SANDWICH SUPREME Soft & Tasty"). Anything
# longer is the owner's sentence about the shelf, which must never become stock.
_NAME_WORDS = 4
_NAME_CHARS = 32


@dataclass(frozen=True)
class ToolContext:
    db: Session
    shop: Shop
    language: Language
    transcript: str
    # The session state (mode, cart, language). Typed loosely so this module never imports the
    # session manager, which imports schemas only.
    session: Any = None


@dataclass(frozen=True)
class ToolResult:
    reply: str
    data: dict[str, Any] | None = None
    status: str = "answer"


class NoArgs(BaseModel):
    """No arguments."""


class ShopInfoArgs(BaseModel):
    """No arguments: the shop is resolved from the session, never from the client."""


class RecordSaleArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Just the product, as the worker named it: no quantity, price or customer words")
    quantity: int = Field(default=1, ge=1, le=999, description="Whole units sold")
    payment_mode: Literal["cash", "upi", "credit"] = "cash"
    customer_name: str | None = Field(default=None, max_length=80, description="Only for credit sales")

    def describe(self) -> str:
        return f"{self.quantity} x {self.product_name} ({self.payment_mode})"


class BasketLineArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Just the product, as the owner named it: no quantity, price or customer words")
    quantity: int = Field(default=1, ge=1, le=999, description="Whole units sold")


class RecordBasketSaleArgs(BaseModel):
    """Several products in one sale, optionally with a khata charge, written as one transaction."""

    lines: list[BasketLineArgs] = Field(
        min_length=1,
        max_length=12,
        description="Every product in this one sale, one entry each.",
    )
    payment_mode: Literal["cash", "upi", "credit"] = "cash"
    customer_name: str | None = Field(
        default=None, max_length=80, description="Whoever the bill belongs to; needed for credit"
    )
    extra_credit_paise: int = Field(
        default=0,
        ge=0,
        le=10_000_000,
        description="Extra amount in paise to charge to that customer's khata in the same entry ('200 rupaye udhaar likh do' = 20000).",
    )


class SalesByItemArgs(BaseModel):
    product_name: str | None = Field(
        default=None,
        max_length=80,
        description=(
            "One product the owner asked about ('how many tomatoes did we sell'). Leave it empty to "
            "hear today's best sellers, most sold first"
        ),
    )
    period: Literal["today", "week"] = Field(default="today", description="today, or the last seven days")


class CheckStockArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Just the product, as the worker named it: no quantity, price or customer words")


class UpdateStockArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(
        ge=0,
        le=99999,
        description="New stock level when mode=set, or the amount received when mode=add. Never negative.",
    )
    mode: Literal["set", "add"] = Field(
        default="set",
        description="set = physical count replaces the level; add = supplier delivery is added to it",
    )


class LookupPriceArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)


class CreditPaymentArgs(BaseModel):
    customer_name: str = Field(min_length=1, max_length=80)
    amount_paise: int | None = Field(
        default=None,
        gt=0,
        le=100_000_000,
        description=(
            "Amount the customer paid, in paise. Rs 1 = 100 paise; Rs 500 = 50000. Leave it out when "
            "the whole khata is being settled ('khata clear kar do, poora cash de diya'): the whole "
            "balance is then read back and taken"
        ),
    )


class PurchaseLineArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Item name exactly as printed")
    quantity: int = Field(gt=0, le=99999, description="Whole units received")
    unit_cost_paise: int = Field(gt=0, le=100_000_000, description="Cost per unit in paise (rupees x 100)")


class RecordPurchaseArgs(BaseModel):
    supplier_name: str = Field(default="", max_length=120)
    invoice_number: str = Field(default="", max_length=60)
    lines: list[PurchaseLineArgs] = Field(min_length=1, max_length=100)


class CustomerOutstandingArgs(BaseModel):
    customer_name: str | None = Field(
        default=None,
        max_length=80,
        description="Leave empty to hear the shop's total credit and the largest balances",
    )
    period: Literal["today", "week"] | None = Field(
        default=None,
        description=(
            "Set when the question is about movement in a window ('what went on the khata today', "
            "'who took credit today') rather than the balance itself: answers that window instead"
        ),
    )


class AddProductArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=120, description="New item name as the owner said it")
    price_paise: int = Field(gt=0, le=10_000_000, description="Selling price in paise per unit (rupees x 100)")
    stock_qty: int = Field(default=0, ge=0, le=99999, description="Opening stock on the shelf")
    unit: str = Field(default="pc", max_length=12, description="pc, kg, packet, litre ...")


class ChangePriceArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    price_paise: int = Field(gt=0, le=10_000_000, description="New selling price in paise")


class PlaceOrderArgs(BaseModel):
    customer_name: str = Field(min_length=1, max_length=80, description="Who the order is for")
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(default=1, ge=1, le=999)
    note: str = Field(default="", max_length=200, description="Pickup time or special instruction")


class ListOrdersArgs(BaseModel):
    """No arguments: open orders for this shop."""


class DeliverOrderArgs(BaseModel):
    customer_name: str = Field(default="", max_length=80, description="Customer whose oldest open order is done")
    order_id: int | None = Field(default=None, ge=1, description="Exact order number when the owner gives one")


class SupplierDuesArgs(BaseModel):
    """No arguments: supplier bills minus payments."""


class PaySupplierArgs(BaseModel):
    supplier_name: str = Field(min_length=1, max_length=120)
    amount_paise: int = Field(gt=0, le=100_000_000, description="Amount paid in paise")


class DeliveryLineArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Product as the owner or the bill names it")
    quantity: int = Field(gt=0, le=9999, description="Whole units that actually arrived")
    unit_cost_paise: int = Field(default=0, ge=0, le=10_000_000, description="Rate from the bill, 0 when unknown")


class NewPriceArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    price_paise: int = Field(gt=0, le=10_000_000, description="What the shop will sell it for")


class SetDeliveryPriceArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    price_paise: int = Field(gt=0, le=10_000_000, description="What the shop will sell it for")


class ExpiryArgs(BaseModel):
    days: int = Field(default=7, ge=0, le=365, description="Look-ahead window in days")


class ReorderArgs(BaseModel):
    """No arguments: suggestions come from stock and the last week of sales."""


class SetupItemArgs(BaseModel):
    """One thing on the shelf, exactly as the owner said it, already turned into numbers."""

    name: str = Field(min_length=1, max_length=80, description="Product name in the language the owner spoke")
    quantity: int = Field(default=0, ge=0, le=100_000, description="How much is on the shelf right now")
    unit: str = Field(default="pc", max_length=20, description="kg, g, litre, ml, packet, pc, dozen, box")
    price_paise: int = Field(
        default=0,
        ge=0,
        le=10_000_000,
        description="Selling price per unit in paise (44 rupees = 4400). Leave 0 if the owner did not say it.",
    )
    add: bool = Field(
        default=False,
        description="True when the owner is adding more of an item already in the list ('6 more jam jars'), not restating it.",
    )
    alias: str = Field(
        default="",
        max_length=80,
        description="Another name customers use for this item, in the owner's words ('sago' for sabudana). Empty when he gave none.",
    )


class SetupStockArgs(BaseModel):
    """The items the owner just listed while the shop is being set up. One read-back covers them all."""

    items: list[SetupItemArgs] = Field(min_length=1)


class SetupStatusArgs(BaseModel):
    """No arguments: setup progress comes from the database and the scratchpad."""


class SetupFinishArgs(BaseModel):
    """No arguments: the shelf already holds the stock; this only opens the shop."""


class RememberArgs(BaseModel):
    """One fact to keep. No amount, quantity, price or supplier order: those are their own tools."""

    content: str = Field(
        min_length=2,
        max_length=400,
        description=(
            "The fact on its own, in the owner's words but complete enough to be read a month later "
            "('aata Sharma ji se aata hai, Monday delivery'). Not a transaction: no rupees charged, "
            "no goods sold, no stock moved."
        ),
    )
    tags: list[str] = Field(
        default_factory=list,
        max_length=8,
        description=(
            "A few short filing words she would search with later, in whatever languages the shop "
            "speaks: the supplier, the product, the topic ('supplier', 'aata', 'delivery')."
        ),
    )


class RecallArgs(BaseModel):
    """What to look for. The query is written by the model, so it can carry synonyms in any script."""

    query: str = Field(
        default="",
        max_length=300,
        description=(
            "The words to search with: the term itself plus the other ways she might have said it, "
            "in any language the shop speaks, space separated ('aata atta flour wheat supplier'). "
            "Leave empty to read back the most recent notes."
        ),
    )
    limit: int = Field(default=5, ge=1, le=10)


class ForgetArgs(BaseModel):
    which: str = Field(
        default="",
        min_length=0,
        max_length=300,
        description=(
            "Which note to drop, in its own words ('Sharma ji wala'). Leave empty to drop the one "
            "just read out."
        ),
    )


Preflight = Callable[[ToolContext, BaseModel], str]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    run: Callable[[ToolContext, Any], ToolResult]
    requires_confirmation: bool = False
    preflight: Preflight | None = None
    # The invoice route parks this tool itself; the planner is never offered it (nested line schemas
    # do not flatten cleanly into the reasoning schema, and a photo is the only real source).
    hidden_from_planner: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "arguments_schema": self.args_model.model_json_schema(),
        }


def _get_shop_info(ctx: ToolContext, args: ShopInfoArgs) -> ToolResult:
    info = shops.info(ctx.db, ctx.shop)
    info["lifecycle"] = lifecycle.state(ctx.db, ctx.shop).value
    return ToolResult(
        reply=messages.shop_info_reply(info=info, language=ctx.language),
        data={"shop_info": info},
    )


def _preflight_sale(ctx: ToolContext, args: RecordSaleArgs) -> str:
    if args.payment_mode == "credit" and not (args.customer_name or "").strip():
        raise CustomerRequired("A credit sale needs a customer name")
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    total = sales.compute_total_paise(product.price_paise, args.quantity)
    return messages.read_back_sale(
        product=formatting.localised_product_name(product.name, product.name_hi, product.name_mr, ctx.language),
        quantity=args.quantity,
        unit=formatting.localised_unit(product.unit, ctx.language),
        total_paise=total,
        mode=args.payment_mode,
        language=ctx.language,
    )


def _record_sale(ctx: ToolContext, args: RecordSaleArgs) -> ToolResult:
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    spoken_name = formatting.localised_product_name(product.name, product.name_hi, product.name_mr, ctx.language)
    customer = None
    if args.customer_name:
        customer = customers.get_or_create_customer(ctx.db, ctx.shop.id, args.customer_name)
    sale = sales.record_sale(
        ctx.db,
        shop=ctx.shop,
        product=product,
        quantity=args.quantity,
        payment_mode=args.payment_mode,
        transcript=ctx.transcript,
        customer=customer,
    )
    return ToolResult(
        reply=messages.sale_saved(product=spoken_name, total_paise=sale.total_paise, language=ctx.language),
        status="saved",
        data={
            "sale": {
                "id": sale.id,
                "product_name": product.name,
                "quantity": sale.quantity,
                "unit": product.unit,
                "unit_price_paise": sale.unit_price_paise,
                "total_paise": sale.total_paise,
                "payment_mode": sale.payment_mode,
            }
        },
    )


def _basket_pairs(ctx: ToolContext, args: RecordBasketSaleArgs) -> list[tuple[Any, int]]:
    return [
        (inventory.find_product(ctx.db, ctx.shop.id, line.product_name), line.quantity)
        for line in args.lines[:12]
    ]


def _basket_lines_spoken(pairs: list[tuple[Any, int]], language: Language) -> list[str]:
    spoken_lines = []
    for product, quantity in pairs:
        item = (
            f"{messages.spoken_count(quantity, language)} {_spoken_unit(product, language)} "
            f"{_spoken_product(product, language)}"
        )
        # The total follows the list. On a one-line bill it already states the only amount.
        if len(pairs) > 1:
            item += f" {formatting.format_rupees(product.price_paise * quantity, language)}"
        spoken_lines.append(item)
    return spoken_lines


def _preflight_basket(ctx: ToolContext, args: RecordBasketSaleArgs) -> str:
    if not (args.customer_name or "").strip() and (args.payment_mode == "credit" or args.extra_credit_paise):
        raise CustomerRequired("A credit sale or khata charge needs a customer name")
    pairs = _basket_pairs(ctx, args)
    total = sum(sales.compute_total_paise(product.price_paise, quantity) for product, quantity in pairs)
    return messages.read_back_basket(
        lines=_basket_lines_spoken(pairs, ctx.language),
        total_paise=total,
        mode=args.payment_mode,
        extra_credit_paise=args.extra_credit_paise,
        customer_name=(args.customer_name or "").strip(),
        language=ctx.language,
    )


def _record_basket(ctx: ToolContext, args: RecordBasketSaleArgs) -> ToolResult:
    pairs = _basket_pairs(ctx, args)
    name = (args.customer_name or "").strip()
    customer = customers.get_or_create_customer(ctx.db, ctx.shop.id, name) if name else None
    rows = sales.record_basket(
        ctx.db,
        shop=ctx.shop,
        lines=pairs,
        payment_mode=args.payment_mode,
        transcript=ctx.transcript,
        customer=customer,
        extra_credit_paise=args.extra_credit_paise,
    )
    total = sum(row.total_paise for row in rows)
    return ToolResult(
        reply=(
            messages.sale_saved(
                product=_basket_lines_spoken(pairs, ctx.language)[0], total_paise=total, language=ctx.language
            )
            if len(pairs) == 1
            else messages.basket_saved(count=len(rows), total_paise=total, language=ctx.language)
        ),
        status="saved",
        data={
            "basket": {
                "total_paise": total,
                "payment_mode": args.payment_mode,
                "customer_name": name or None,
                "extra_credit_paise": args.extra_credit_paise,
                "lines": [
                    {
                        "product_name": product.name,
                        "quantity": row.quantity,
                        "unit_price_paise": row.unit_price_paise,
                        "total_paise": row.total_paise,
                    }
                    for (product, _qty), row in zip(pairs, rows)
                ],
            }
        },
    )


def _spoken_product(product, language: Language) -> str:
    return formatting.localised_product_name(product.name, product.name_hi, product.name_mr, language)


def _spoken_unit(product, language: Language) -> str:
    return formatting.localised_unit(product.unit, language)


def _sales_by_item(ctx: ToolContext, args: SalesByItemArgs) -> ToolResult:
    since = analytics.period_start(args.period)
    if args.product_name:
        product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
        rows = analytics.item_sales(ctx.db, ctx.shop.id, since=since, product_id=product.id)
        name = _spoken_product(product, ctx.language)
        if not rows:
            reply = messages.sold_none_reply(product=name, period=args.period, language=ctx.language)
        else:
            row = rows[0]
            reply = messages.sold_reply(
                product=name,
                quantity=f"{row['quantity']} {_spoken_unit(product, ctx.language)}",
                total_paise=int(row["total_paise"]),
                period=args.period,
                language=ctx.language,
            )
        return ToolResult(reply=reply, data={"period": args.period, "items": rows})

    rows = analytics.item_sales(ctx.db, ctx.shop.id, since=since, limit=5)
    if not rows:
        reply = messages.no_sales_reply(period=args.period, language=ctx.language)
    else:
        reply = messages.best_sellers_reply(
            items=[f"{row['product_name']} {row['quantity']} {row['unit']}" for row in rows],
            period=args.period,
            language=ctx.language,
        )
    return ToolResult(reply=reply, data={"period": args.period, "items": rows})


def _low_stock(ctx: ToolContext, args: NoArgs) -> ToolResult:
    rows = analytics.low_stock_items(ctx.db, ctx.shop.id)
    if not rows:
        reply = messages.low_stock_empty(ctx.language)
    else:
        reply = messages.low_stock_items_reply(
            items=[f"{row['product_name']} {row['quantity']} {row['unit']}" for row in rows],
            language=ctx.language,
        )
    return ToolResult(reply=reply, data={"low_stock": rows})


def _check_stock(ctx: ToolContext, args: CheckStockArgs) -> ToolResult:
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    return ToolResult(
        reply=messages.stock_reply(
            product=_spoken_product(product, ctx.language),
            quantity=product.stock_qty,
            unit=_spoken_unit(product, ctx.language),
            language=ctx.language,
        ),
        data={
            "stock": {
                "product_name": product.name,
                "quantity": product.stock_qty,
                "unit": product.unit,
                "low_stock": product.stock_qty <= LOW_STOCK_THRESHOLD,
            }
        },
    )


def _preflight_stock_update(ctx: ToolContext, args: UpdateStockArgs, *, delivery: bool = False) -> str:
    if _shelf_is_locked(ctx, delivery=delivery):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    return messages.read_back_stock(
        product=_spoken_product(product, ctx.language),
        quantity=args.quantity,
        unit=_spoken_unit(product, ctx.language),
        adding=args.mode == "add",
        language=ctx.language,
    )


def _update_stock(ctx: ToolContext, args: UpdateStockArgs, *, delivery: bool = False) -> ToolResult:
    if _shelf_is_locked(ctx, delivery=delivery):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    spoken_name = _spoken_product(product, ctx.language)
    unit = _spoken_unit(product, ctx.language)
    if args.mode == "add":
        inventory.receive_stock(ctx.db, product, quantity=args.quantity, note=ctx.transcript[:200])
        movement = "added"
    else:
        movement = inventory.set_stock(ctx.db, product, quantity=args.quantity, note=ctx.transcript[:200])
    ctx.db.commit()
    ctx.db.refresh(product)
    if movement is None:
        reply = messages.stock_unchanged(
            product=spoken_name, quantity=product.stock_qty, unit=unit, language=ctx.language
        )
    else:
        reply = messages.stock_updated(
            product=spoken_name, quantity=product.stock_qty, unit=unit, language=ctx.language
        )
    return ToolResult(
        reply=reply,
        status="saved",
        data={
            "stock_update": {
                "product_name": product.name,
                "quantity": product.stock_qty,
                "unit": product.unit,
                "mode": args.mode,
                "changed": movement is not None,
            }
        },
    )


def _lookup_price(ctx: ToolContext, args: LookupPriceArgs) -> ToolResult:
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    return ToolResult(
        reply=messages.price_reply(
            product=_spoken_product(product, ctx.language),
            price_paise=product.price_paise,
            unit=_spoken_unit(product, ctx.language),
            language=ctx.language,
        ),
        data={
            "price": {
                "product_name": product.name,
                "price_paise": product.price_paise,
                "unit": product.unit,
            }
        },
    )


def _credit_paid_paise(ctx: ToolContext, args: CreditPaymentArgs, customer) -> int:
    """What the customer handed over: the amount said, or the whole khata when none was said."""
    if args.amount_paise is not None:
        return args.amount_paise
    owed = customers.outstanding_paise(ctx.db, customer)
    if owed <= 0:
        raise CreditOverpaid(
            messages.credit_nothing_owed(customer=customer.name, language=ctx.language),
            customer=customer.name,
            outstanding_paise=0,
        )
    return owed


def _preflight_credit_payment(ctx: ToolContext, args: CreditPaymentArgs) -> str:
    customer = customers.require_customer(ctx.db, ctx.shop.id, args.customer_name)
    owed = customers.outstanding_paise(ctx.db, customer)
    paid = _credit_paid_paise(ctx, args, customer)
    if paid > owed:
        raise CreditOverpaid(
            messages.credit_overpaid(customer=customer.name, outstanding_paise=owed, language=ctx.language),
            customer=customer.name,
            outstanding_paise=owed,
        )
    return messages.read_back_credit_payment(
        customer=customer.name,
        amount_paise=paid,
        remaining_paise=owed - paid,
        language=ctx.language,
    )


def _record_credit_payment(ctx: ToolContext, args: CreditPaymentArgs) -> ToolResult:
    customer = customers.require_customer(ctx.db, ctx.shop.id, args.customer_name)
    payment, remaining = customers.record_payment(
        ctx.db,
        shop_id=ctx.shop.id,
        customer=customer,
        amount_paise=_credit_paid_paise(ctx, args, customer),
        transcript=ctx.transcript,
    )
    return ToolResult(
        reply=messages.credit_payment_saved(
            customer=customer.name, remaining_paise=remaining, language=ctx.language
        ),
        status="saved",
        data={
            "credit_payment": {
                "id": payment.id,
                "customer_name": customer.name,
                "amount_paise": payment.amount_paise,
                "outstanding_paise": remaining,
            }
        },
    )


def _customer_outstanding(ctx: ToolContext, args: CustomerOutstandingArgs) -> ToolResult:
    if args.period:
        since = customers.start_of_today(ctx.db)
        if args.period == "week":
            since = since - timedelta(days=6)
        moves = customers.moves_since(ctx.db, ctx.shop.id, since)
        if args.customer_name:
            customer = customers.require_customer(ctx.db, ctx.shop.id, args.customer_name)
            moves = [move for move in moves if move["customer"] == customer.name]
        return ToolResult(
            reply=messages.khata_moves(moves=moves, period=args.period, language=ctx.language),
            data={"outstanding": {"period": args.period, "moves": moves}},
        )
    if args.customer_name:
        customer = customers.require_customer(ctx.db, ctx.shop.id, args.customer_name)
        owed = customers.outstanding_paise(ctx.db, customer)
        return ToolResult(
            reply=messages.outstanding_reply(
                customer=customer.name, amount_paise=owed, language=ctx.language
            ),
            data={
                "outstanding": {
                    "customer_name": customer.name,
                    "amount_paise": owed,
                }
            },
        )
    people = customers.debtors(ctx.db, ctx.shop.id)
    total = customers.total_credit_paise(ctx.db, ctx.shop.id)
    return ToolResult(
        reply=messages.outstanding_summary(
            total_paise=total,
            debtors=[(person.name, person.credit_paise) for person in people],
            language=ctx.language,
        ),
        data={
            "outstanding": {
                "total_paise": total,
                "debtors": [{"customer_name": person.name, "amount_paise": person.credit_paise} for person in people],
            }
        },
    )


def _preflight_purchase(ctx: ToolContext, args: RecordPurchaseArgs) -> str:
    spoken_lines: list[str] = []
    total = 0
    for line in args.lines:
        product = inventory.find_product(ctx.db, ctx.shop.id, line.product_name)
        name = _spoken_product(product, ctx.language)
        unit = _spoken_unit(product, ctx.language)
        total += purchases.line_total_paise(line.quantity, line.unit_cost_paise)
        spoken_lines.append(
            f"{name} {formatting.spoken_count(line.quantity, ctx.language)} {unit} @ "
            f"{formatting.format_rupees(line.unit_cost_paise, ctx.language)}"
        )
    return messages.read_back_purchase(
        supplier=args.supplier_name,
        lines=spoken_lines,
        total_paise=total,
        language=ctx.language,
    )


def _record_purchase(ctx: ToolContext, args: RecordPurchaseArgs) -> ToolResult:
    purchase = purchases.record_purchase(
        ctx.db,
        ctx.shop,
        supplier_name=args.supplier_name,
        invoice_number=args.invoice_number,
        lines=[line.model_dump() for line in args.lines],
        source="invoice",
    )
    return ToolResult(
        reply=messages.purchase_saved(
            supplier=purchase.supplier_name,
            lines_count=len(purchase.items),
            total_paise=purchase.total_paise,
            language=ctx.language,
        ),
        status="saved",
        data={
            "purchase": {
                "id": purchase.id,
                "supplier_name": purchase.supplier_name,
                "invoice_number": purchase.invoice_number,
                "total_paise": purchase.total_paise,
                "lines": len(purchase.items),
            }
        },
    )


def _preflight_order(ctx: ToolContext, args: PlaceOrderArgs) -> str:
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    total = sales.compute_total_paise(product.price_paise, args.quantity)
    return messages.read_back_order(
        customer=args.customer_name,
        product=_spoken_product(product, ctx.language),
        quantity=args.quantity,
        unit=_spoken_unit(product, ctx.language),
        total_paise=total,
        language=ctx.language,
    )


def _preflight_delivery(ctx: ToolContext, args: DeliverOrderArgs) -> str:
    order = order_service.find_open(
        ctx.db, ctx.shop.id, customer_name=args.customer_name, order_id=args.order_id
    )
    item = order.items[0]
    product = inventory.get_product(ctx.db, ctx.shop.id, item.product_id)
    return messages.read_back_delivery(
        customer=order.customer_name,
        product=_spoken_product(product, ctx.language),
        quantity=item.quantity,
        unit=_spoken_unit(product, ctx.language),
        language=ctx.language,
    )


def _place_order(ctx: ToolContext, args: PlaceOrderArgs) -> ToolResult:
    order = order_service.place(
        ctx.db,
        ctx.shop,
        customer_name=args.customer_name,
        product_query=args.product_name,
        quantity=args.quantity,
        note=args.note,
    )
    item = order.items[0]
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    spoken = _spoken_product(product, ctx.language)
    unit = _spoken_unit(product, ctx.language)
    return ToolResult(
        reply=messages.order_saved(
            customer=order.customer_name,
            product=spoken,
            quantity=item.quantity,
            unit=unit,
            total_paise=order.total_paise,
            language=ctx.language,
        ),
        status="saved",
        data={
            "summary": f"Order #{order.id}: {item.quantity} {product.unit} {product.name} for {order.customer_name}",
            "order": {
                "id": order.id,
                "customer_name": order.customer_name,
                "product_name": product.name,
                "quantity": item.quantity,
                "unit": product.unit,
                "total_paise": order.total_paise,
                "status": order.status,
            },
        },
    )


def _list_orders(ctx: ToolContext, args: ListOrdersArgs) -> ToolResult:
    rows = []
    for order in order_service.open_orders(ctx.db, ctx.shop.id):
        item = order.items[0] if order.items else None
        rows.append(
            {
                "id": order.id,
                "customer_name": order.customer_name,
                "item": f"{item.quantity} x {item.product.name}" if item else "order",
                "total_paise": order.total_paise,
                "status": order.status,
            }
        )
    return ToolResult(reply=messages.orders_reply(orders=rows, language=ctx.language), data={"orders": rows})


def _preflight_delivery(ctx: ToolContext, args: DeliverOrderArgs) -> str:
    order = order_service.find_open(ctx.db, ctx.shop.id, customer_name=args.customer_name, order_id=args.order_id)
    item = order.items[0]
    product = inventory.get_product(ctx.db, ctx.shop.id, item.product_id)
    return messages.read_back_delivery(
        customer=order.customer_name,
        product=_spoken_product(product, ctx.language),
        quantity=item.quantity,
        unit=_spoken_unit(product, ctx.language),
        language=ctx.language,
    )


def _deliver_order(ctx: ToolContext, args: DeliverOrderArgs) -> ToolResult:
    order = order_service.find_open(ctx.db, ctx.shop.id, customer_name=args.customer_name, order_id=args.order_id)
    item = order.items[0]
    product = inventory.get_product(ctx.db, ctx.shop.id, item.product_id)
    spoken = _spoken_product(product, ctx.language)
    unit = _spoken_unit(product, ctx.language)
    order_service.deliver(ctx.db, ctx.shop, order)
    return ToolResult(
        reply=messages.delivery_saved(
            customer=order.customer_name,
            product=spoken,
            quantity=item.quantity,
            unit=unit,
            language=ctx.language,
        ),
        status="saved",
        data={
            "summary": f"Delivered order #{order.id} to {order.customer_name}",
            "order": {
                "id": order.id,
                "customer_name": order.customer_name,
                "product_name": product.name,
                "quantity": item.quantity,
                "unit": product.unit,
                "status": order.status,
            },
        },
    )


def _supplier_dues(ctx: ToolContext, args: SupplierDuesArgs) -> ToolResult:
    dues = order_service.supplier_dues(ctx.db, ctx.shop.id)
    return ToolResult(
        reply=messages.supplier_dues_reply(dues=dues, language=ctx.language),
        data={"supplier_dues": dues},
    )


def _match_supplier(ctx: ToolContext, supplier_name: str) -> dict:
    clean = supplier_name.strip().lower()
    for row in order_service.supplier_dues(ctx.db, ctx.shop.id):
        if clean and (clean in row["supplier"].lower() or row["supplier"].lower() in clean):
            return row
    raise SupplierNotFound(f"'{supplier_name}' has no bill on record", name=supplier_name)


def _preflight_supplier_payment(ctx: ToolContext, args: PaySupplierArgs) -> str:
    row = _match_supplier(ctx, args.supplier_name)
    if args.amount_paise > row["due_paise"]:
        raise SupplierOverpaid(
            f"{row['supplier']} is only owed {row['due_paise']} paise",
            supplier=row["supplier"],
            due_paise=row["due_paise"],
        )
    return messages.read_back_supplier_payment(
        supplier=row["supplier"],
        amount_paise=args.amount_paise,
        remaining_paise=row["due_paise"] - args.amount_paise,
        language=ctx.language,
    )


def _pay_supplier(ctx: ToolContext, args: PaySupplierArgs) -> ToolResult:
    payment, remaining = order_service.pay_supplier(
        ctx.db, ctx.shop, supplier_name=args.supplier_name, amount_paise=args.amount_paise
    )
    return ToolResult(
        reply=messages.supplier_paid(
            supplier=payment.supplier_name,
            amount_paise=payment.amount_paise,
            remaining_paise=remaining,
            language=ctx.language,
        ),
        status="saved",
        data={
            "summary": f"Paid {payment.supplier_name} {payment.amount_paise} paise",
            "supplier_payment": {
                "id": payment.id,
                "supplier_name": payment.supplier_name,
                "amount_paise": payment.amount_paise,
                "remaining_paise": remaining,
            },
        },
    )


def _preflight_new_product(ctx: ToolContext, args: AddProductArgs) -> str:
    if _shelf_is_locked(ctx):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    return messages.read_back_new_product(
        product=args.product_name,
        price_paise=args.price_paise,
        stock_qty=args.stock_qty,
        unit=formatting.localised_unit(args.unit, ctx.language),
        language=ctx.language,
    )


def _add_product(ctx: ToolContext, args: AddProductArgs) -> ToolResult:
    if _shelf_is_locked(ctx):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    product = catalog.add_product(
        ctx.db,
        ctx.shop,
        name=args.product_name,
        price_paise=args.price_paise,
        stock_qty=args.stock_qty,
        unit=args.unit,
        expires_on=catalog.suggest_expiry(args.product_name),
    )
    return ToolResult(
        reply=messages.product_added(
            product=_spoken_product(product, ctx.language),
            price_paise=product.price_paise,
            stock_qty=product.stock_qty,
            unit=_spoken_unit(product, ctx.language),
            language=ctx.language,
        ),
        status="saved",
        data={
            "summary": f"Added product {product.name} at {product.price_paise} paise",
            "product": {"id": product.id, "name": product.name, "price_paise": product.price_paise},
        },
    )


def _preflight_price_change(ctx: ToolContext, args: ChangePriceArgs) -> str:
    if _shelf_is_locked(ctx) and not _prices_the_open_bill(ctx, args.product_name):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    return messages.read_back_price_change(
        product=_spoken_product(product, ctx.language),
        old_price_paise=product.price_paise,
        new_price_paise=args.price_paise,
        unit=_spoken_unit(product, ctx.language),
        language=ctx.language,
    )


def _change_price(ctx: ToolContext, args: ChangePriceArgs) -> ToolResult:
    # A rate agreed for the bill already on the counter is that bill's line, not a shelf change; any
    # other price move waits for closing time.
    if _shelf_is_locked(ctx) and not _prices_the_open_bill(ctx, args.product_name):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    product, old = catalog.update_price(
        ctx.db, ctx.shop, product_query=args.product_name, price_paise=args.price_paise
    )
    if old == product.price_paise:
        reply = messages.price_unchanged(
            product=_spoken_product(product, ctx.language),
            price_paise=product.price_paise,
            unit=_spoken_unit(product, ctx.language),
            language=ctx.language,
        )
    else:
        reply = messages.price_changed(
            product=_spoken_product(product, ctx.language),
            old_price_paise=old,
            new_price_paise=product.price_paise,
            unit=_spoken_unit(product, ctx.language),
            language=ctx.language,
        )
    return ToolResult(
        reply=reply,
        status="saved",
        data={
            "summary": f"{product.name} price {old} -> {product.price_paise} paise",
            "price_change": {
                "product_name": product.name,
                "old_price_paise": old,
                "new_price_paise": product.price_paise,
            },
        },
    )


def _expiry_check(ctx: ToolContext, args: ExpiryArgs) -> ToolResult:
    items = insights.expiry_report(ctx.db, ctx.shop.id, days=args.days)
    return ToolResult(
        reply=messages.expiry_reply(items=items, days=args.days, language=ctx.language),
        data={"expiring": items},
    )


def _reorder_suggest(ctx: ToolContext, args: ReorderArgs) -> ToolResult:
    items = insights.reorder_report(ctx.db, ctx.shop.id)
    return ToolResult(
        reply=messages.reorder_reply(items=items, language=ctx.language),
        data={"reorder": items},
    )


def _setup_status(ctx: ToolContext, args: SetupStatusArgs) -> ToolResult:
    state = setup.context(ctx.db, ctx.shop, ctx.language)
    queued = state.get("queued_items") or []
    if state["on_shelf"]:
        reply = messages.setup_shelf(items=state["on_shelf"], language=ctx.language)
    elif queued:
        # A shelf nothing is written to yet: the list he just said is the answer. Name the lines, and
        # speak a bare count only when he asked for one ("kitne item hain").
        if any(
            word in ctx.transcript.lower()
            for word in ("कितने", "किती", "कितना", "kitne", "kitni", "kitna", "how many")
        ):
            reply = messages.setup_progress(items_count=len(queued), language=ctx.language)
        else:
            reply = messages.setup_queue(items=queued, language=ctx.language)
    else:
        reply = messages.setup_needs_stock(ctx.language)
    return ToolResult(reply=reply, data={"setup": state, "lifecycle": lifecycle.state(ctx.db, ctx.shop).value})


class SetupNeedsPrice(MeghnaError):
    """The owner listed items but left a price out; ask for that one price and change nothing."""


def _setup_lines(ctx: ToolContext, args: SetupStockArgs) -> list[dict[str, Any]]:
    """Every spoken line, priced or not: the queue decides what to ask, not this filter."""
    cap = get_settings().setup_batch_max
    # A read-back the owner just confirmed is the batch he said a turn ago, so "did he say it now" is
    # the wrong question on a "haan": only a fresh listing is read against this turn's words.
    replay = spoken.detect_confirmation(ctx.transcript) is not None
    lines_in = [item.model_dump() for item in args.items]
    # The parked lines were already trimmed against the sentence that said them; running them through
    # the same trimmer with "bas save kar do" as the transcript blanked the names and lost the batch.
    merged = lines_in if replay else spoken.merge_stock(lines_in, ctx.transcript)
    said = set(slots.folded(ctx.transcript).split())
    queued = slots.load(ctx.db, ctx.shop.id).get("items") or []
    lines: list[dict[str, Any]] = []
    for item in merged[:cap]:
        name = " ".join(str(item.get("name", "")).split())[:80]
        if not name:
            continue
        # A shelf line names something the owner named, in a word or four. A sentence — "I can't read
        # this one", "biscuits on Suresh's khata" — or a name nobody said this turn is a comment or an
        # answer to the open question, never stock.
        words = name.split()
        if not replay and (len(words) > _NAME_WORDS or len(name) > _NAME_CHARS):
            continue
        if not replay and said and not slots.said_in(name, ctx.transcript):
            continue
        # "नाही", "photo", "haan" are the owner talking about the list, not things on it.
        if slots.folded(name) in slots.not_a_name():
            continue
        # The same item said again in the other script, or with a word missing: it is the line already
        # queued, so the numbers land on that line instead of a second row nobody prices.
        for known in queued:
            if slots.same_item(name, known.get("name") or ""):
                name = known["name"]
                break
        quantity = int(item.get("quantity") or 0)
        unit = setup.normalise_unit(str(item.get("unit") or "pc"))
        label = units.pack_label(unit)
        if label:
            row = units.factor_for(ctx.db, ctx.shop.id, label)
            known = units.fixed_factor(label) or ((row.factor, row.base_unit) if row else None)
            if known is not None:
                quantity, unit = units.convert(quantity, label, known[0], known[1])
        lines.append(
            {
                "name": name,
                "quantity": quantity,
                "unit": unit,
                "price_paise": int(item.get("price_paise") or 0),
                "alias": (item.get("alias") or "").strip(),
                "add": bool(item.get("add")),
            }
        )
    if not lines:
        # Nothing in this turn was a shelf item: the owner was answering the open question, or saying
        # something else, so say what the list looks like instead of calling his shelf empty.
        question = slots.ask_next(ctx.db, ctx.shop.id, ctx.language)
        queued = slots.load(ctx.db, ctx.shop.id).get("items") or []
        if question:
            raise SetupNeedsPrice(question)
        if queued:
            raise SetupNeedsPrice(messages.setup_progress(items_count=len(queued), language=ctx.language))
        raise SetupNeedsStock(messages.setup_needs_stock(ctx.language))
    return lines


def _preflight_setup_stock(ctx: ToolContext, args: SetupStockArgs) -> str:
    lines = _setup_lines(ctx, args)
    payload = slots.merge(ctx.db, ctx.shop.id, lines, source="voice")
    if not slots.complete(payload):
        question = slots.ask_next(ctx.db, ctx.shop.id, ctx.language)
        raise SetupNeedsPrice(question or messages.setup_needs_stock(ctx.language))
    priced = slots.priced_items(payload)
    # The scratchpad holds exactly what was read back, so a restart can still repeat the question.
    setup.remember_lines(ctx.shop.id, priced)
    return messages.read_back_setup_stock(items=priced, language=ctx.language)


def _setup_add_stock(ctx: ToolContext, args: SetupStockArgs) -> ToolResult:
    # What the owner confirmed is the queue he heard read back, not the arguments of the turn that
    # parked them: 10 jam jars plus "6 more" was written as 6 because the write took the parked line.
    # The orchestrator already validated this proposal against the current draft. A second
    # language check here misread confirmations such as "હા" as fresh product descriptions.
    pending = getattr(ctx.session, "pending", None)
    if (pending and pending.tool == "setup_add_stock") or spoken.detect_confirmation(ctx.transcript) is not None:
        lines = slots.priced_items(slots.load(ctx.db, ctx.shop.id))
    else:
        fresh = [line for line in _setup_lines(ctx, args) if line["price_paise"] > 0]
        slots.merge(ctx.db, ctx.shop.id, fresh, source="voice")
        lines = slots.priced_items(slots.load(ctx.db, ctx.shop.id))
    if not lines:
        raise SetupNeedsStock(messages.setup_needs_stock(ctx.language))
    products = setup.add_stock(ctx.db, ctx.shop, lines, ctx.language)
    state = setup.mark_collecting(ctx.db, ctx.shop, lines)
    slots.clear(ctx.db, ctx.shop.id)
    total = setup.product_count(ctx.db, ctx.shop.id)
    return ToolResult(
        reply=messages.setup_stock_saved(added=len(products), total=total, language=ctx.language),
        status="saved",
        data={
            "summary": f"Setup: {len(products)} items added, {total} in the list",
            "setup": setup.context(ctx.db, ctx.shop, ctx.language),
            "products": [
                {
                    "name": product.name,
                    "quantity": product.stock_qty,
                    "unit": product.unit,
                    "price_paise": product.price_paise,
                }
                for product in products
            ],
            "items_count": state.items_count,
        },
    )


def _preflight_setup_finish(ctx: ToolContext, args: SetupFinishArgs) -> str:
    # The queue counts as shelf: "save kar do" reads back the items it is about to write, not zero.
    payload = slots.load(ctx.db, ctx.shop.id)
    if payload["items"] and not slots.complete(payload):
        raise SetupNeedsPrice(slots.ask_next(ctx.db, ctx.shop.id, ctx.language))
    queued = len(slots.priced_items(payload))
    count = setup.product_count(ctx.db, ctx.shop.id) + queued
    if count == 0:
        raise SetupNeedsStock(messages.setup_needs_stock(ctx.language))
    return messages.read_back_setup_finish(items_count=count, language=ctx.language)


def _setup_finish(ctx: ToolContext, args: SetupFinishArgs) -> ToolResult:
    # One confirmation, two writes: the priced queue becomes the catalogue and the shop opens. The
    # owner said "haan" to the read-back that named both, so neither write happens off a bare word.
    payload = slots.load(ctx.db, ctx.shop.id)
    if payload["items"] and not slots.complete(payload):
        raise SetupNeedsPrice(slots.ask_next(ctx.db, ctx.shop.id, ctx.language))
    priced = slots.priced_items(payload)
    if priced:
        setup.add_stock(ctx.db, ctx.shop, priced, ctx.language)
        setup.mark_collecting(ctx.db, ctx.shop, priced)
        slots.clear(ctx.db, ctx.shop.id)
    row = setup.finish(ctx.db, ctx.shop, ctx.language)
    shops.set_open(ctx.db, ctx.shop, open=True)
    return ToolResult(
        reply=messages.setup_ready(items_count=row.items_count, language=ctx.language),
        status="saved",
        data={
            "summary": f"Setup complete: {row.items_count} items on the shelf",
            "setup": setup.context(ctx.db, ctx.shop, ctx.language),
            "items_count": row.items_count,
        },
    )


# Specs the spec table does not carry but live paths still reach: the onboarding script, the
# invoice route's hidden purchase tool, the shop report, and the four reads/writes that live in a
# mode rather than the spec's own table. Everything else that once stood here is gone — the spec
# table below is the registry.
def _preflight_open_shop(ctx: ToolContext, args: NoArgs) -> str:
    return messages.read_back_shop_open(ctx.language)


def _open_shop(ctx: ToolContext, args: NoArgs) -> ToolResult:
    if shops.is_open(ctx.shop):
        return ToolResult(reply=messages.shop_already_open(ctx.language), data={"is_open": True})
    shops.set_open(ctx.db, ctx.shop, open=True)
    return ToolResult(reply=messages.shop_opened(ctx.language), data={"is_open": True}, status="saved")


def _preflight_close_shop(ctx: ToolContext, args: NoArgs) -> str:
    payload = slots.load(ctx.db, ctx.shop.id)
    totals = lifecycle.day_totals(ctx.db, ctx.shop)
    return messages.read_back_shop_close(
        draft_items=len(payload["items"]),
        cart_lines=len(_cart(ctx)),
        language=ctx.language,
        sales_count=totals.sales_count,
        total_paise=totals.total_paise,
    )


def _close_shop(ctx: ToolContext, args: NoArgs) -> ToolResult:
    if not shops.is_open(ctx.shop):
        return ToolResult(reply=messages.shop_already_closed(ctx.language), data={"is_open": False})
    # The bill the owner rang up before saying "close" is money already earned: it is written first,
    # then the shop closes, instead of vanishing with the cart.
    bill_reply = ""
    cart = _cart(ctx)
    if cart:
        name = ((ctx.session.bill_customer if ctx.session is not None else None) or "").strip()
        basket = RecordBasketSaleArgs(
            lines=[BasketLineArgs(product_name=line["product_name"], quantity=int(line["quantity"])) for line in cart],
            payment_mode="cash",
            customer_name=name or None,
        )
        try:
            bill_reply = _record_basket(ctx, basket).reply
        except MeghnaError as exc:
            logger.info("bill could not be saved before closing: %s", exc)
        else:
            if ctx.session is not None:
                ctx.session.cart = []
    totals = lifecycle.day_totals(ctx.db, ctx.shop)
    shops.set_open(ctx.db, ctx.shop, open=False)
    if ctx.session is not None:
        ctx.session.mode = "IDLE"
        ctx.session.cart = []
    ack = messages.shop_closed_ack(
        ctx.language,
        sales_count=totals.sales_count,
        total_paise=totals.total_paise,
        cash_paise=totals.cash_paise,
        upi_paise=totals.upi_paise,
        credit_paise=totals.credit_paise,
        khata_paid_paise=totals.khata_paid_paise,
    )
    return ToolResult(
        reply=f"{bill_reply} {ack}".strip() if bill_reply else ack,
        data={
            "is_open": False,
            "lifecycle": lifecycle.Lifecycle.CLOSED.value,
            "day_totals": {
                "sales_count": totals.sales_count,
                "total_paise": totals.total_paise,
                "cash_paise": totals.cash_paise,
                "upi_paise": totals.upi_paise,
                "credit_paise": totals.credit_paise,
                "khata_paid_paise": totals.khata_paid_paise,
            },
        },
        status="saved",
    )


LEGACY_TOOLS: dict[str, ToolSpec] = {
    "get_shop_info": ToolSpec(
        name="get_shop_info",
        description=(
            "Read-only. Today's numbers: how many sales and the total, split by how the money came "
            "in (cash, UPI, on credit), plus product count, low-stock count, outstanding customer "
            "credit, and the shop's own name and address. Call this for any question about the day's "
            "takings or how much was sold ('aaj ka hisaab', 'kitni sale hui', 'how much did we sell "
            "today'); which customer paid or took credit is read_balance, not this."
        ),
        args_model=ShopInfoArgs,
        run=_get_shop_info,
    ),
    "record_purchase": ToolSpec(
        name="record_purchase",
        description=(
            "Records a supplier invoice (or a purchase) after the lines have been read back and "
            "confirmed. Parked by the invoice scan route; not offered to the planner."
        ),
        args_model=RecordPurchaseArgs,
        run=_record_purchase,
        requires_confirmation=True,
        preflight=_preflight_purchase,
        hidden_from_planner=True,
    ),
    "supplier_dues": ToolSpec(
        name="supplier_dues",
        description=(
            "Read-only. What the shop still owes each supplier (purchases minus payments). Use for "
            "'supplier ko kitna dena hai', 'dukaan ka bill baki'."
        ),
        args_model=SupplierDuesArgs,
        run=_supplier_dues,
    ),
    "pay_supplier": ToolSpec(
        name="pay_supplier",
        description=(
            "Use when the owner pays a supplier: 'Sharma ko do hazaar de do', 'शर्मा को दो हज़ार रुपये दे दो', "
            "'Sharma Distributors ko payment kar do'. Records the money against that supplier's bill, after a "
            "read-back and confirmation. Refused if the amount is more than what is owed."
        ),
        args_model=PaySupplierArgs,
        run=_pay_supplier,
        requires_confirmation=True,
        preflight=_preflight_supplier_payment,
    ),
    "expiry_check": ToolSpec(
        name="expiry_check",
        description=(
            "Read-only. Products whose printed date is near, soonest first. Use for 'kya kharab hone "
            "wala hai', 'expiry check karo'."
        ),
        args_model=ExpiryArgs,
        run=_expiry_check,
    ),
    "reorder_suggest": ToolSpec(
        name="reorder_suggest",
        description=(
            "Read-only. What to buy again, with quantities, from shelf stock and the last week's sales "
            "speed. Use for 'kya mangana hai', 'reorder batao'."
        ),
        args_model=ReorderArgs,
        run=_reorder_suggest,
    ),
    "setup_status": ToolSpec(
        name="setup_status",
        description=(
            "Read-only. First-run progress: how many items are on the shelf and what to ask next. Use "
            "when the owner asks 'kya karna hai', 'kahan se shuru karein', or repeats himself."
        ),
        args_model=SetupStatusArgs,
        run=_setup_status,
    ),
    "setup_add_stock": ToolSpec(
        name="setup_add_stock",
        description=(
            "First-run only: puts the items the owner just listed on the shelf — name, quantity, unit "
            "and selling price in paise — after a single read-back and confirmation. Use this instead "
            "of record_sale while the shop is being set up. Items may be several in one sentence."
        ),
        args_model=SetupStockArgs,
        run=_setup_add_stock,
        requires_confirmation=True,
        preflight=_preflight_setup_stock,
    ),
    "setup_finish": ToolSpec(
        name="setup_finish",
        description=(
            "First-run only: opens the shop once the shelf has stock, after a read-back and "
            "confirmation. Use when the owner says the shelf is complete or asks to start ('bas', "
            "'shuru karo', 'ready hai'). Refused while the list is still empty."
        ),
        args_model=SetupFinishArgs,
        run=_setup_finish,
        requires_confirmation=True,
        preflight=_preflight_setup_finish,
    ),
}


def tool_docs() -> list[dict[str, Any]]:
    return [spec.document() for spec in TOOLS.values() if not spec.hidden_from_planner]


def resolve(name: str) -> ToolSpec | None:
    return TOOLS.get(name)


__all__ = [
    "TOOLS",
    "CheckStockArgs",
    "CreditPaymentArgs",
    "CustomerOutstandingArgs",
    "LookupPriceArgs",
    "PurchaseLineArgs",
    "RecordPurchaseArgs",
    "RecordSaleArgs",
    "SetupFinishArgs",
    "SetupStockArgs",
    "ToolContext",
    "ToolResult",
    "ToolSpec",
    "UpdateStockArgs",
    "resolve",
    "tool_docs",
]


# ---- Phase 1: the spec's per-mode tool surface ------------------------------------------------
#
# The planner is offered exactly these tools, mode by mode (`engine/modes.py` holds the table).
# Services still do every write; this layer only translates a spoken intention into one call and a
# sentence back.


class CreateShopArgs(BaseModel):
    name: str = Field(min_length=1, max_length=80, description="The shop's name as the owner said it")
    owner_name: str = Field(default="", max_length=80)
    address: str = Field(default="", max_length=160)


class SetLanguageArgs(BaseModel):
    language: Literal["hi", "en", "mr"]


class UpdateProductArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Which product, as the owner said it")
    new_name: str | None = Field(default=None, max_length=80)
    unit: str | None = Field(default=None, max_length=20)


class AddAliasArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(
        min_length=1, max_length=6, description="Every other name the owner uses for it, one entry each"
    )


class DisableProductArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)


class AddSupplierArgs(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(default="", max_length=24)
    notes: str = Field(default="", max_length=200)


class UpdateSupplierArgs(BaseModel):
    supplier_name: str = Field(min_length=1, max_length=80)
    phone: str | None = Field(default=None, max_length=24)
    notes: str | None = Field(default=None, max_length=200)


class LinkSupplierArgs(BaseModel):
    supplier_name: str = Field(min_length=1, max_length=80)
    product_name: str = Field(min_length=1, max_length=80)
    usual_price_paise: int = Field(gt=0, le=10_000_000, description="What that supplier charges, in paise")


class ReceiveDeliveryArgs(BaseModel):
    """A delivery either as one simple line (the old stock-in) or as a reconciled bill."""

    supplier_name: str = Field(default="", max_length=120, description="Whose delivery; empty means the bill that is waiting")
    lines: list[DeliveryLineArgs] = Field(default_factory=list, description="Only the lines that differ from the bill")
    new_prices: list[NewPriceArgs] = Field(default_factory=list, description="Selling price for an item the shelf does not have yet")
    note: str = Field(default="", max_length=160)
    # The single-line form: 'aata 20 kilo aa gaya'. No bill, no correction, just stock.
    product_name: str = Field(default="", max_length=80)
    quantity: int | None = Field(default=None, gt=0, le=100_000)
    unit_cost_paise: int | None = Field(default=None, gt=0, le=10_000_000)


class AdjustStockArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(
        ge=0,
        le=100_000,
        description=(
            "How many are on the shelf now when reason is 'count'; how many were spoilt, broken or "
            "thrown away when reason is 'damage' (they are taken off that count)"
        ),
    )
    reason: Literal["count", "damage"] = Field(
        default="count",
        description="'damage' when the owner says goods were spoilt, broken, expired or thrown away",
    )


class CartAddArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(default=1, ge=1, le=999)
    # The spoken pack word and, once the shop has said it, how many pieces one holds.
    pack: str | None = Field(default=None, max_length=40)
    pack_size: int = Field(default=0, ge=0, le=9999)


class SaleLineArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(default=1, ge=1, le=999)


class StartSaleArgs(BaseModel):
    """Opening a bill. Every line the owner named in one breath rides along, and so does the payment
    method when they said it, so the only thing left for them is "haan"."""

    product_name: str = Field(default="", max_length=80, description="One-line shorthand for a single item")
    quantity: int = Field(default=1, ge=1, le=999)
    items: list[SaleLineArgs] = Field(
        default_factory=list, max_length=12, description="All the items when the owner names several"
    )
    payment_mode: Literal["cash", "upi", "credit"] | None = Field(
        default=None,
        description="How they pay when the owner said it: cash, upi, or credit for khata / udhaar / "
                    "'on the book' / 'on <name>'s account' — credit means the bill goes on that person's khata",
    )
    customer_name: str | None = Field(
        default=None, max_length=80, description="Whoever the bill belongs to: a name, a relation, a house"
    )


class CartRemoveArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int | None = Field(default=None, ge=1, le=999, description="Leave empty to remove the line")


class CartSetArgs(BaseModel):
    """A correction: the line should bill exactly this many, whatever it said before."""

    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(ge=1, le=999)


class CameraAskArgs(BaseModel):
    """The camera tools take no arguments: the photo comes on its own request after the ask."""


class CatalogBatchLine(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(default=1, ge=1, le=9999)


class AddCatalogBatchArgs(BaseModel):
    supplier_name: str = Field(default="", max_length=120)
    items: list[CatalogBatchLine] = Field(min_length=1, max_length=60)


def _cart_total_paise(ctx: ToolContext) -> int:
    return sum(sales.compute_total_paise(product.price_paise, quantity) for product, quantity in _cart_pairs(ctx))


def _prices_the_open_bill(ctx: ToolContext, product_name: str) -> bool:
    """Whether this rate change is for a line already rung up on the counter."""
    cart = getattr(getattr(ctx, "session", None), "cart", None) or []
    wanted = (product_name or "").strip().lower()
    if not wanted:
        return False
    for line in cart:
        name = str(line.get("product_name") or "").strip().lower()
        if name and (name == wanted or name in wanted or wanted in name):
            return True
    return False


def _shelf_is_locked(ctx: ToolContext, *, delivery: bool = False) -> bool:
    """The shelf is edited before opening or after closing, never under a running counter.

    A price or count changed mid-sale is charged to the customer already at the counter, and the
    owner sees a line that no longer matches what she read out. `delivery` is the one exception:
    goods arriving from a supplier are not a catalogue decision.
    """
    return bool(getattr(ctx.shop, "is_open", False)) and not delivery


def _scan_catalog(ctx: ToolContext, args: NoArgs) -> ToolResult:
    """Ask for the photo. Nothing is read or written until the frame arrives."""
    return ToolResult(
        reply=messages.catalog_scan_requested(ctx.language),
        status="answer",
        data={"camera": "catalog"},
    )


def _check_cash(ctx: ToolContext, args: NoArgs) -> ToolResult:
    """Ask for the notes. The frame endpoint counts them and parks the payment."""
    if not _cart(ctx):
        raise InvalidQuantity("The bill is empty")
    return ToolResult(
        reply=messages.cash_requested(ctx.language),
        status="answer",
        data={"camera": "cash"},
    )


def _scan_supplier(ctx: ToolContext, args: NoArgs) -> ToolResult:
    """Ask for the card or bill. The frame endpoint reads name and number and parks `add_supplier`.

    Nothing is written until the owner confirms the name and number read off the photo, so a card
    that half-reads (a name but no number, or the number but no name) comes back as a question.
    """
    return ToolResult(
        reply=messages.supplier_card_requested(ctx.language),
        status="answer",
        data={"camera": "supplier_card"},
    )


def _catalog_matches(ctx: ToolContext, args: AddCatalogBatchArgs) -> tuple[list[tuple[Any, int]], list[str]]:
    matches: list[tuple[Any, int]] = []
    unknown: list[str] = []
    for line in args.items:
        try:
            product = inventory.find_product(ctx.db, ctx.shop.id, line.product_name)
        except ProductNotFound:
            unknown.append(line.product_name)
            continue
        matches.append((product, line.quantity))
    return matches, unknown


def _preflight_catalog_batch(ctx: ToolContext, args: AddCatalogBatchArgs) -> str:
    matches, unknown = _catalog_matches(ctx, args)
    if not matches:
        raise ProductNotFound(", ".join(unknown), query=", ".join(unknown))
    known = [f"{product.name} {quantity} {_spoken_unit(product, ctx.language)}" for product, quantity in matches]
    return messages.catalog_batch(
        known=known,
        unknown=unknown,
        supplier=args.supplier_name.strip(),
        language=ctx.language,
    )


def _add_catalog_batch(ctx: ToolContext, args: AddCatalogBatchArgs) -> ToolResult:
    if _shelf_is_locked(ctx):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    matches, unknown = _catalog_matches(ctx, args)
    if not matches:
        raise ProductNotFound(", ".join(unknown), query=", ".join(unknown))
    for product, quantity in matches:
        inventory.receive_stock(ctx.db, product, quantity=quantity, note=ctx.transcript[:200])
    ctx.db.commit()
    supplier = args.supplier_name.strip()
    return ToolResult(
        reply=messages.catalog_batch_saved(count=len(matches), supplier=supplier, language=ctx.language),
        status="saved",
        data={
            "summary": f"catalog batch {len(matches)} items",
            "catalog_batch": [
                {"product_name": product.name, "quantity": quantity, "stock_qty": product.stock_qty}
                for product, quantity in matches
            ],
            "unknown": unknown,
        },
    )


class TakePaymentArgs(BaseModel):
    payment_mode: Literal["cash", "upi", "credit"] = Field(default="cash")
    customer_name: str | None = Field(default=None, max_length=80, description="Needed for credit")
    extra_credit_paise: int = Field(default=0, ge=0, le=10_000_000)
    cash_received_paise: int | None = Field(
        default=None,
        ge=0,
        le=100_000_000,
        description="Cash counted or heard, e.g. 500 for a 500 rupee note. Change is worked out from it.",
    )


class AddCustomerArgs(BaseModel):
    customer_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(default="", max_length=24)


class AddCreditArgs(BaseModel):
    customer_name: str = Field(min_length=1, max_length=80)
    amount_paise: int = Field(gt=0, le=10_000_000)
    note: str = Field(default="", max_length=200)


class DraftOrderArgs(BaseModel):
    supplier_name: str = Field(
        default="",
        max_length=80,
        description="The supplier the owner named; leave empty to use each product's usual supplier",
    )
    items: list[BasketLineArgs] = Field(
        default_factory=list, max_length=12, description="Leave empty to draft from what is running low"
    )
    note: str = Field(default="", max_length=200)


class EditOrderArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(ge=0, le=9999, description="The new quantity; 0 removes the line")


class SendOrderArgs(BaseModel):
    note: str = Field(default="", max_length=200)


class InboxItemArgs(BaseModel):
    item_id: str | None = Field(default=None, description="Leave empty for the next item")


# ---- cart ------------------------------------------------------------------------------------


def _cart(ctx: ToolContext) -> list[dict[str, Any]]:
    return list(getattr(ctx.session, "cart", None) or [])


def _cart_pairs(ctx: ToolContext) -> list[tuple[Any, int]]:
    pairs = []
    for line in _cart(ctx):
        product = inventory.find_product(ctx.db, ctx.shop.id, line["product_name"])
        pairs.append((product, int(line["quantity"])))
    return pairs


def _cart_total_paise(ctx: ToolContext) -> int:
    return sum(int(line["unit_price_paise"]) * int(line["quantity"]) for line in _cart(ctx))


def _store_cart(ctx: ToolContext, lines: list[dict[str, Any]]) -> None:
    if ctx.session is not None:
        ctx.session.cart = lines
        if not lines:
            ctx.session.bill_customer = None
            ctx.session.bill_payment = None


class SmallerUnitRequired(InvalidQuantity):
    code = "smaller_unit_required"


def _check_sale_unit(ctx: ToolContext, product: Product) -> None:
    if spoken.needs_smaller_unit(ctx.transcript, product.unit):
        raise SmallerUnitRequired({
            "en": f"{product.name} is tracked in whole {product.unit} units. I can't bill a smaller amount.",
            "hi": f"{product.name} का हिसाब पूरे {product.unit} में है। इससे कम का बिल नहीं बना सकती।",
            "mr": f"{product.name} चा हिशोब पूर्ण {product.unit} मध्ये आहे. त्यापेक्षा कमीचे बिल करता येत नाही.",
        }[ctx.language])


def _start_sale(ctx: ToolContext, args: StartSaleArgs) -> ToolResult:
    if not shops.is_open(ctx.shop):
        raise ShopClosed(messages.shop_closed_refusal(ctx.language))
    lines = list(args.items)
    if args.product_name.strip():
        lines.insert(0, SaleLineArgs(product_name=args.product_name, quantity=args.quantity))
    # Check before clearing a previous cart or adding the first line of a mixed bill.
    if any(spoken.needs_smaller_unit(ctx.transcript, unit) for unit in ("kg", "litre")):
        for line in lines:
            try:
                product = inventory.find_product(ctx.db, ctx.shop.id, line.product_name)
            except ProductNotFound:
                continue
            _check_sale_unit(ctx, product)
    if ctx.session is not None:
        ctx.session.cart = []
        # A new bill starts with the money words of this breath, never an earlier bill's.
        ctx.session.bill_payment = ctx.session.turn_payment
        ctx.session.bill_customer = (args.customer_name or "").strip() or None
    # With the goods in hand, "what are we selling?" is a question the owner already answered.
    reply = "" if lines else messages.sale_mode(ctx.language)
    missing: list[str] = []
    resolved = 0
    added: ToolResult | None = None
    for line in lines:
        try:
            added = _add_item(ctx, CartAddArgs(product_name=line.product_name, quantity=line.quantity))
            resolved += 1
        except AmbiguousProduct:
            raise
        except ProductNotFound:
            # The name is not on the shelf. The rest of the basket still bills, and the unknown name
            # is said back — never dropped in silence, which is how "olive oil" vanished from a bill.
            missing.append(line.product_name.strip())
    if missing and not resolved:
        # Nothing on this bill could be found: that is the old contract, one error naming the item.
        raise ProductNotFound(missing[0])
    if lines and not missing and added is not None and len(lines) == 1:
        reply = added.reply
    elif lines:
        reply = messages.bill_lines_added(
            count=len(_cart(ctx)), total_paise=_cart_total_paise(ctx), language=ctx.language
        )
    if missing:
        reply = f"{reply} {messages.not_in_catalogue(names=', '.join(missing), language=ctx.language)}".strip()
    if args.customer_name and args.customer_name.strip():
        note = messages.customer_on_bill(
            customer=args.customer_name.strip(),
            # A name identifies the bill. Only a payment cue heard from the owner indicates credit.
            credit=getattr(ctx.session, "turn_payment", None) == "credit",
            language=ctx.language,
        )
        reply = f"{reply} {note}".strip()
    data: dict[str, Any] = {"mode": "SALE", "cart": _cart(ctx), "total_paise": _cart_total_paise(ctx)}
    if lines and args.payment_mode:
        data["payment_mode"] = args.payment_mode
        data["customer_name"] = args.customer_name
    return ToolResult(reply=reply, data=data)


class PackSizeUnknown(MeghnaError):
    """A pack word mid-sale with no count yet: one question, then the shop remembers it."""

    code = "pack_size_unknown"

    def __init__(self, label: str, language: str) -> None:
        super().__init__(messages.setup_ask_pack(label=label, language=language))
        self.label = label


def answers_parked(parked: dict[str, Any], args: Any) -> dict[str, Any] | None:
    """The parked write as this turn now answers it, or None when this turn is a different job.

    A read-back asks for what it did not hear ("cash or khata?"), and the answer comes in the same
    breath as the yes — "haan, nakad de do" — so the model calls the same tool again with that
    detail filled in. Every detail the parked call already had must come back unchanged: a field it
    changed is new work, which gets its own read-back.
    """
    blank = (None, "", [], {}, 0)
    kept = {k: v for k, v in (parked or {}).items() if v not in blank}
    merged = dict(kept)
    for key, value in args.model_dump().items():
        if value in blank:
            continue
        if key in kept and kept[key] != value:
            return None
        merged[key] = value
    return merged


def _with_spoken_count(ctx: ToolContext, args: CartAddArgs, product: Product) -> CartAddArgs:
    """A line the plan left at one, while the words put a count beside the goods: use the words.

    The plan is the reader of meaning; this is only the case where it defaulted a number it heard —
    "do maggi" read as the verb, an English item name against a Hindi one.
    """
    if args.quantity != 1 or not ctx.transcript:
        return args
    for name in (args.product_name, product.name):
        found = spoken.quantity_near(ctx.transcript, name)
        if found:
            return args.model_copy(update={"quantity": found})
    return args


def _packed_quantity(ctx: ToolContext, product: Product, args: CartAddArgs) -> int:
    """The pieces the owner actually means: "2 dozen" is 24, "2 peti" is two of whatever it holds."""
    count = args.quantity
    word = args.pack
    if word is None:
        said = spoken.spoken_pack(ctx.transcript)
        if said is None:
            return count
        spoken_count, word = said
        if spoken_count is not None and spoken_count != count:
            return count  # the model already turned the packs into pieces; do not count them twice
    measure = units.measure_factor(word)
    if measure is not None:
        converted = units.to_base(count, word, product.unit)
        return converted[0] if converted else count
    label = units.pack_label(word)
    if label is None:
        return count
    if args.pack_size:
        units.remember(ctx.db, ctx.shop.id, label, product.unit, args.pack_size)
        return count * args.pack_size
    fixed = units.fixed_factor(label)
    if fixed is not None:
        return count * fixed[0]
    stored = units.factor_for(ctx.db, ctx.shop.id, label)
    if stored is not None and stored.base_unit == product.unit:
        return count * stored.factor
    raise PackSizeUnknown(label, ctx.language)


def _add_item(ctx: ToolContext, args: CartAddArgs) -> ToolResult:
    if not shops.is_open(ctx.shop):
        raise ShopClosed(messages.shop_closed_refusal(ctx.language))
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    _check_sale_unit(ctx, product)
    quantity = _packed_quantity(ctx, product, _with_spoken_count(ctx, args, product))
    cart = _cart(ctx)
    already = sum(int(line["quantity"]) for line in cart if line["product_id"] == product.id)
    if already + quantity > int(product.stock_qty):
        raise InsufficientStock(
            messages.insufficient_stock(
                _spoken_product(product, ctx.language), int(product.stock_qty), already + quantity,
                product.unit, ctx.language,
            ),
            item=product.name,
            have=int(product.stock_qty),
            want=already + quantity,
            unit=product.unit,
        )
    for line in cart:
        if line["product_id"] == product.id:
            line["quantity"] = int(line["quantity"]) + quantity
            break
    else:
        cart.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "quantity": quantity,
                "unit_price_paise": product.price_paise,
            }
        )
    _store_cart(ctx, cart)
    return ToolResult(
        reply=messages.cart_line_added(
            product=_spoken_product(product, ctx.language),
            quantity=quantity,
            total_paise=_cart_total_paise(ctx),
            language=ctx.language,
        ),
        data={"cart": cart, "total_paise": _cart_total_paise(ctx)},
    )


def _set_quantity(ctx: ToolContext, args: CartSetArgs) -> ToolResult:
    """The owner restated a line's count: bill exactly that, not a difference from what it was."""
    if not shops.is_open(ctx.shop):
        raise ShopClosed(messages.shop_closed_refusal(ctx.language))
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    _check_sale_unit(ctx, product)
    if args.quantity > int(product.stock_qty):
        raise InsufficientStock(
            messages.insufficient_stock(
                _spoken_product(product, ctx.language), int(product.stock_qty), args.quantity,
                product.unit, ctx.language,
            ),
            item=product.name,
            have=int(product.stock_qty),
            want=args.quantity,
            unit=product.unit,
        )
    cart = _cart(ctx)
    kept: list[dict[str, Any]] = []
    found = False
    for line in cart:
        if line["product_id"] == product.id:
            line["quantity"] = args.quantity
            found = True
        kept.append(line)
    if not found:
        return _add_item(ctx, CartAddArgs(product_name=args.product_name, quantity=args.quantity))
    _store_cart(ctx, kept)
    return ToolResult(
        reply=messages.cart_quantity_set(
            product=_spoken_product(product, ctx.language),
            quantity=args.quantity,
            total_paise=_cart_total_paise(ctx),
            language=ctx.language,
        ),
        data={"cart": kept, "total_paise": _cart_total_paise(ctx)},
    )


def _remove_item(ctx: ToolContext, args: CartRemoveArgs) -> ToolResult:
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    cart = _cart(ctx)
    kept: list[dict[str, Any]] = []
    for line in cart:
        if line["product_id"] != product.id:
            kept.append(line)
            continue
        if args.quantity is None:
            continue
        left = int(line["quantity"]) - args.quantity
        if left > 0:
            line["quantity"] = left
            kept.append(line)
    _store_cart(ctx, kept)
    return ToolResult(
        reply=messages.cart_line_removed(
            product=_spoken_product(product, ctx.language),
            total_paise=_cart_total_paise(ctx),
            language=ctx.language,
        ),
        data={"cart": kept, "total_paise": _cart_total_paise(ctx)},
    )


def _read_total(ctx: ToolContext, args: NoArgs) -> ToolResult:
    pairs = _cart_pairs(ctx)
    if not pairs:
        return ToolResult(reply=messages.cart_empty(ctx.language), data={"cart": [], "total_paise": 0})
    lines = _basket_lines_spoken(pairs, ctx.language)
    total = sum(product.price_paise * quantity for product, quantity in pairs)
    return ToolResult(
        reply=messages.cart_total(lines=lines, total_paise=total, language=ctx.language),
        data={"cart": _cart(ctx), "total_paise": total},
    )


def _cart_basket_args(ctx: ToolContext, args: TakePaymentArgs) -> RecordBasketSaleArgs:
    cart = _cart(ctx)
    if not cart or any("supplier_id" in line for line in cart):
        raise InvalidQuantity("The bill is empty")
    return RecordBasketSaleArgs(
        lines=[BasketLineArgs(product_name=line["product_name"], quantity=int(line["quantity"])) for line in cart],
        payment_mode=args.payment_mode,
        customer_name=args.customer_name or getattr(ctx.session, "bill_customer", None),
        extra_credit_paise=args.extra_credit_paise,
    )


def _split_shortfall(ctx: ToolContext, args: TakePaymentArgs, total: int) -> TakePaymentArgs:
    """Cash short of the bill, with a person named, is the rest on that person's khata.

    An owner says the cash they took and who it was for; which part went on the book is arithmetic
    the tool can do. Without a name there is nobody to owe the difference, so it stays a question.
    """
    received = args.cash_received_paise
    customer = (args.customer_name or getattr(ctx.session, "bill_customer", None) or "").strip()
    if (
        args.payment_mode == "cash"
        and received is not None
        and received < total
        and not args.extra_credit_paise
        and customer
    ):
        return args.model_copy(update={"extra_credit_paise": total - received})
    return args


def _preflight_take_payment(ctx: ToolContext, args: TakePaymentArgs) -> str:
    total = _cart_total_paise(ctx)
    args = _split_shortfall(ctx, args, total)
    readback = _preflight_basket(ctx, _cart_basket_args(ctx, args))
    received = args.cash_received_paise
    if args.payment_mode == "cash" and received is not None:
        if received < total and not args.extra_credit_paise:
            raise CashShort(total_paise=total, received_paise=received)
        if received > total:
            readback = f"{readback} {messages.cash_change(total_paise=total, received_paise=received, change_paise=received - total, language=ctx.language)}"
    return readback


def _take_payment(ctx: ToolContext, args: TakePaymentArgs) -> ToolResult:
    if not shops.is_open(ctx.shop):
        raise ShopClosed(messages.shop_closed_refusal(ctx.language))
    total = _cart_total_paise(ctx)
    args = _split_shortfall(ctx, args, total)
    result = _record_basket(ctx, _cart_basket_args(ctx, args))
    _store_cart(ctx, [])
    received = args.cash_received_paise
    if args.payment_mode == "cash" and received is not None:
        if received > total:
            change = received - total
            return ToolResult(
                reply=f"{result.reply} {messages.cash_change(total_paise=total, received_paise=received, change_paise=change, language=ctx.language)}",
                status=result.status,
                data={**(result.data or {}), "cash_received_paise": received, "change_paise": change},
            )
        if args.extra_credit_paise:
            # The gap is not "short": it is on the book. Say so, with the amount and the name.
            customer = (args.customer_name or getattr(ctx.session, "bill_customer", None) or "").strip()
            return ToolResult(
                reply=f"{result.reply} {messages.khata_pending(received_paise=received, pending_paise=int(args.extra_credit_paise), customer=customer, language=ctx.language)}",
                status=result.status,
                data={**(result.data or {}), "cash_received_paise": received, "extra_credit_paise": int(args.extra_credit_paise)},
            )
    return result


def _cancel_sale(ctx: ToolContext, args: NoArgs) -> ToolResult:
    _store_cart(ctx, [])
    if ctx.session is not None:
        ctx.session.mode = "IDLE"
        ctx.session.bill_payment = None
    return ToolResult(reply=messages.sale_cancelled(ctx.language), data={"cart": []}, status="cancelled")


# ---- catalog ---------------------------------------------------------------------------------


def _create_shop(ctx: ToolContext, args: CreateShopArgs) -> ToolResult:
    ctx.shop.name = args.name.strip()
    if args.owner_name.strip():
        ctx.shop.owner_name = args.owner_name.strip()
    if args.address.strip():
        ctx.shop.address = args.address.strip()
    ctx.db.commit()
    return ToolResult(reply=messages.shop_updated(name=ctx.shop.name, language=ctx.language))


def _set_language(ctx: ToolContext, args: SetLanguageArgs) -> ToolResult:
    ctx.shop.preferred_language = args.language
    if ctx.session is not None:
        ctx.session.language = args.language
    ctx.db.commit()
    return ToolResult(reply=messages.language_set(args.language), data={"language": args.language})


def _update_product(ctx: ToolContext, args: UpdateProductArgs) -> ToolResult:
    if _shelf_is_locked(ctx):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name, active_only=False)
    if args.new_name and args.new_name.strip():
        product.name = args.new_name.strip()
    if args.unit and args.unit.strip():
        product.unit = args.unit.strip()
    ctx.db.commit()
    return ToolResult(reply=messages.product_updated(product=product.name, language=ctx.language))


def _add_alias(ctx: ToolContext, args: AddAliasArgs) -> ToolResult:
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name, active_only=False)
    existing = {
        alias.strip().lower()
        for alias in ctx.db.scalars(select(ProductAlias.alias).where(ProductAlias.product_id == product.id))
    }
    added = []
    for alias in args.aliases:
        name = alias.strip()
        if name and name.lower() not in existing:
            ctx.db.add(ProductAlias(shop_id=ctx.shop.id, product_id=product.id, alias=name))
            added.append(name)
    ctx.db.commit()
    return ToolResult(
        reply=messages.aliases_added(product=product.name, aliases=added or args.aliases, language=ctx.language),
        data={"product": product.name, "aliases": added},
        status="saved",
    )


def _disable_product(ctx: ToolContext, args: DisableProductArgs) -> ToolResult:
    if _shelf_is_locked(ctx):
        raise CatalogueLocked(messages.catalogue_needs_closed_shop(ctx.language))
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    product.is_active = False
    ctx.db.commit()
    return ToolResult(reply=messages.product_disabled(product=product.name, language=ctx.language))


# ---- suppliers -------------------------------------------------------------------------------


def _find_supplier(ctx: ToolContext, name: str) -> Supplier:
    wanted = name.strip().lower()
    for supplier in ctx.db.scalars(select(Supplier).where(Supplier.shop_id == ctx.shop.id)):
        if supplier.name.strip().lower() == wanted:
            return supplier
    raise SupplierNotFound(f"No supplier named '{name}'", name=name)


def _list_suppliers(ctx: ToolContext, args: NoArgs) -> ToolResult:
    rows = ctx.db.scalars(
        select(Supplier).where(Supplier.shop_id == ctx.shop.id).order_by(Supplier.name)
    ).all()
    named = [f"{row.name} {row.phone}" if row.phone else row.name for row in rows]
    if not named:
        return ToolResult(
            reply=messages.no_suppliers(ctx.language),
            data={"suppliers": []},
        )
    return ToolResult(
        reply=messages.supplier_list(items=named, language=ctx.language),
        data={
            "suppliers": [{"name": row.name, "phone": row.phone} for row in rows],
        },
    )


def _add_supplier(ctx: ToolContext, args: AddSupplierArgs) -> ToolResult:
    """The strict gate: a name and a real 10-digit number, or no supplier.

    Without the number the supplier can be neither messaged nor recognised when they write back, so
    the tool refuses and says what it needs instead of creating half a supplier that fails later.
    """
    name = args.name.strip()
    phone = normalize_phone(args.phone)
    if not phone:
        # A name without a number is not a failure: it is the first half of the supplier, kept in a
        # draft so the owner only has to say the number next.
        from app.agent import drafts

        drafts.put(ctx.db, ctx.shop.id, "add_supplier", {"name": name, "notes": args.notes.strip()})
        ctx.db.commit()
        return ToolResult(
            reply=messages.supplier_phone_needed(supplier=name, language=ctx.language),
            data={"supplier": name, "needs": "phone"},
            status="answer",
        )
    taken = supplier_channel.find_supplier(ctx.db, ctx.shop.id, phone)
    if taken is not None and taken.name.strip().lower() != name.lower():
        return ToolResult(
            reply=messages.supplier_phone_taken(supplier=taken.name, language=ctx.language),
            data={"supplier": taken.name, "phone": phone},
        )
    existing = next(
        (
            row
            for row in ctx.db.scalars(select(Supplier).where(Supplier.shop_id == ctx.shop.id))
            if row.name.strip().lower() == name.lower()
        ),
        None,
    )
    if existing is not None:
        existing.phone = args.phone.strip() or existing.phone
        existing.whatsapp_phone = phone
        if args.notes.strip():
            existing.notes = args.notes.strip()
        ctx.db.commit()
        return ToolResult(
            reply=messages.supplier_updated(supplier=existing.name, language=ctx.language),
            data={"supplier": existing.name, "phone": phone, "updated": True},
            status="saved",
        )
    supplier = Supplier(
        shop_id=ctx.shop.id,
        name=name,
        phone=args.phone.strip(),
        whatsapp_phone=phone,
        notes=args.notes.strip(),
    )
    ctx.db.add(supplier)
    ctx.db.commit()
    from app.agent import drafts

    # The name-only draft is finished: left open it would keep claiming the next digits said aloud.
    drafts.mark(ctx.db, ctx.shop.id, "add_supplier", "confirmed")
    ctx.db.commit()
    return ToolResult(
        reply=messages.supplier_added(supplier=supplier.name, language=ctx.language),
        data={"supplier": supplier.name, "phone": phone},
        status="saved",
    )


def _update_supplier(ctx: ToolContext, args: UpdateSupplierArgs) -> ToolResult:
    supplier = _find_supplier(ctx, args.supplier_name)
    if args.phone is not None:
        supplier.phone = args.phone.strip()
    if args.notes is not None:
        supplier.notes = args.notes.strip()
    ctx.db.commit()
    return ToolResult(
        reply=messages.supplier_updated(supplier=supplier.name, language=ctx.language), status="saved"
    )


def _link_supplier(ctx: ToolContext, args: LinkSupplierArgs) -> ToolResult:
    supplier = _find_supplier(ctx, args.supplier_name)
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name, active_only=False)
    link = ctx.db.scalars(
        select(SupplierProduct).where(
            SupplierProduct.supplier_id == supplier.id, SupplierProduct.product_id == product.id
        )
    ).first()
    if link is None:
        link = SupplierProduct(
            shop_id=ctx.shop.id, supplier_id=supplier.id, product_id=product.id, usual_price_paise=args.usual_price_paise
        )
        ctx.db.add(link)
    else:
        link.usual_price_paise = args.usual_price_paise
    ctx.db.commit()
    return ToolResult(
        reply=messages.supplier_linked(
            product=product.name, supplier=supplier.name, price_paise=args.usual_price_paise, language=ctx.language
        ),
        status="saved",
    )


# ---- stock -----------------------------------------------------------------------------------


def _preflight_adjust(ctx: ToolContext, args: AdjustStockArgs) -> str:
    """The count that will be left, not the size of the change: "take two off, twenty-two left"."""
    if args.reason == "damage":
        product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
        return _preflight_stock_update(
            ctx,
            UpdateStockArgs(
                product_name=args.product_name,
                quantity=max(0, int(product.stock_qty) - args.quantity),
                mode="set",
            ),
        )
    return _preflight_stock_update(
        ctx,
        UpdateStockArgs(product_name=args.product_name, quantity=args.quantity, mode="set"),
    )


def _adjust_stock(ctx: ToolContext, args: AdjustStockArgs) -> ToolResult:
    if args.reason == "damage":
        product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
        quantity = max(0, product.stock_qty - args.quantity)
        return _update_stock(ctx, UpdateStockArgs(product_name=args.product_name, quantity=quantity, mode="set"))
    return _update_stock(
        ctx, UpdateStockArgs(product_name=args.product_name, quantity=args.quantity, mode="set")
    )


# ---- khata -----------------------------------------------------------------------------------


def _add_customer(ctx: ToolContext, args: AddCustomerArgs) -> ToolResult:
    customer = customers.get_or_create_customer(ctx.db, ctx.shop.id, args.customer_name)
    if args.phone.strip():
        customer.phone = args.phone.strip()
    ctx.db.commit()
    return ToolResult(reply=messages.customer_added(customer=customer.name, language=ctx.language))


def _read_balance(ctx: ToolContext, args: CustomerOutstandingArgs) -> ToolResult:
    return _customer_outstanding(ctx, args)


def _preflight_add_credit(ctx: ToolContext, args: AddCreditArgs) -> str:
    customer = customers.get_or_create_customer(ctx.db, ctx.shop.id, args.customer_name)
    due = customers.outstanding_paise(ctx.db, customer) + args.amount_paise
    return messages.read_back_credit_charge(
        customer=customer.name, amount_paise=args.amount_paise, due_paise=due, language=ctx.language
    )


def _add_credit(ctx: ToolContext, args: AddCreditArgs) -> ToolResult:
    customer = customers.get_or_create_customer(ctx.db, ctx.shop.id, args.customer_name)
    entry = ledger.charge_khata(
        ctx.db,
        shop_id=ctx.shop.id,
        customer=customer,
        amount_paise=args.amount_paise,
        note=args.note.strip() or "khata charge",
        transcript=ctx.transcript,
    )
    # Flush first: the ledger pair points at the khata row, and an id that is still None reads as
    # "ref=khata/None" in the log — a reference that cannot be followed.
    ctx.db.flush()
    ledger.post(
        ctx.db,
        shop_id=ctx.shop.id,
        debit_account="customer_khata",
        credit_account="sales",
        amount_paise=args.amount_paise,
        memo=args.note.strip() or "khata charge",
        ref_type="khata",
        ref_id=entry.id,
    )
    ctx.db.commit()
    due = customers.outstanding_paise(ctx.db, customer)
    return ToolResult(
        reply=messages.credit_charge_saved(
            customer=customer.name, amount_paise=args.amount_paise, due_paise=due, language=ctx.language
        ),
        data={"customer": customer.name, "amount_paise": args.amount_paise, "due_paise": due},
        status="saved",
    )


# ---- what the shop remembers -------------------------------------------------------------------
#
# Strict separation is the feature. A note changes nothing that can be counted, so it can never be
# the right answer for a sentence that has goods, rupees, a quantity, a price or a supplier in it —
# those belong to the sale, khata, stock and supplier tools, which write to their own ledgers. The
# descriptions say that to the model every turn, and the tool below refuses nothing: it trusts the
# model to route, and the eval proves the routing from the database, not from the reply.


def _remember(ctx: ToolContext, args: RememberArgs) -> ToolResult:
    note = notes.remember(ctx.db, ctx.shop.id, args.content, tags=args.tags)
    return ToolResult(
        status="saved",
        reply=messages.note_saved(content=note.content, language=ctx.language),
        data={"note": {"id": note.id, "content": note.content, "tags": note.tags}},
    )


def _recall(ctx: ToolContext, args: RecallArgs) -> ToolResult:
    # A question can arrive with no words of its own ("what did I tell you?"): the owner's turn is
    # then the query, in whatever language she said it, and nothing is hard-coded.
    asked = args.query.strip()
    found = notes.recall(ctx.db, ctx.shop.id, asked or ctx.transcript, limit=args.limit)
    if not found:
        return ToolResult(status="answer", reply=messages.no_notes(ctx.language), data={"notes": []})
    # One question about one thing is answered by the one note that answers it. Reading back
    # whatever the ranker also liked is what makes the shop feel like it repeats everything it was
    # ever told; a second note is said only when the owner's own words touched it too. An open
    # question ("what do you remember?") still gets the newest few, which is what it asked for.
    said = found[:3]
    if asked:
        said = [found[0], *[row for row in found[1:] if row["matched_words"]][:1]]
    return ToolResult(
        status="answer",
        reply=messages.notes_reply(notes=[row["content"] for row in said], language=ctx.language),
        data={
            "notes": [
                {
                    "id": row["id"],
                    "content": row["content"],
                    "tags": row["tags"],
                    "score": round(row["score"], 4),
                    "matched_words": row["matched_words"],
                }
                for row in found
            ],
            # "weak" says the notes came back on meaning alone, which a small model is unsure about:
            # the model should say what it has and let her correct it rather than assert it.
            "confidence": "strong" if any(row["matched_words"] for row in found) else "weak",
        },
    )


def _forget(ctx: ToolContext, args: ForgetArgs) -> ToolResult:
    # "forget that one" can leave `which` empty; the owner's own words are then the query.
    asked = args.which.strip() or ctx.transcript
    found = notes.recall(ctx.db, ctx.shop.id, asked, limit=4)
    if not found:
        return ToolResult(status="answer", reply=messages.no_notes(ctx.language), data={"notes": []})
    # "forget the note about the shop timing": every note holds "the" and "about", so the keyword
    # half hits them all. What tells them apart is how many of the owner's own words each one
    # carries. When one note carries strictly more, it is the note meant; a tie is a real question.
    hits = {row["id"]: notes.word_hits(row["content"], asked) for row in found}
    best = max(hits.values())
    leaders = [row for row in found if hits[row["id"]] == best] if best else found
    if best and len(leaders) == 1:
        found = leaders
    elif len(found) > 1:
        # Nothing is deleted on a guess: the list goes back and she says which one.
        return ToolResult(
            status="answer",
            reply=messages.which_note(notes=[row["content"] for row in found], language=ctx.language),
            data={"notes": [{"id": row["id"], "content": row["content"]} for row in found], "forgotten": None},
        )
    note = notes.forget(ctx.db, ctx.shop.id, found[0]["id"])
    return ToolResult(
        status="saved",
        reply=messages.note_forgotten(content=note.content, language=ctx.language),
        data={"forgotten": {"id": note.id, "content": note.content}},
    )


# ---- supplier order --------------------------------------------------------------------------


def _supplier_choice(ctx: ToolContext, product) -> tuple[Supplier | None, int | None]:
    row = ctx.db.execute(
        select(SupplierProduct).where(SupplierProduct.shop_id == ctx.shop.id, SupplierProduct.product_id == product.id)
        .order_by(SupplierProduct.usual_price_paise)
    ).first()
    if row is None:
        return None, None
    link = row[0]
    supplier = ctx.db.get(Supplier, link.supplier_id)
    return supplier, link.usual_price_paise


def _supplier_rate(ctx: ToolContext, supplier: Supplier, product) -> int | None:
    link = ctx.db.execute(
        select(SupplierProduct).where(
            SupplierProduct.shop_id == ctx.shop.id,
            SupplierProduct.supplier_id == supplier.id,
            SupplierProduct.product_id == product.id,
        )
    ).scalar_one_or_none()
    return link.usual_price_paise if link is not None else None


def _draft_order(ctx: ToolContext, args: DraftOrderArgs) -> ToolResult:
    from app.services import supplier_channel

    named: Supplier | None = None
    if args.supplier_name.strip():
        try:
            named = supplier_channel.match_supplier(ctx.db, ctx.shop.id, args.supplier_name)
        except SupplierNotFound:
            # Not a crash: the owner named someone the shop does not know yet, so ask to add them
            # rather than reading an English internal string back at her.
            return ToolResult(
                reply=messages.supplier_not_found(args.supplier_name, language=ctx.language),
                data={"lines": [], "supplier_unknown": args.supplier_name},
            )
    wanted: list[tuple[Any, int, str]] = []
    if args.items:
        for line in args.items:
            try:
                product = inventory.find_product(ctx.db, ctx.shop.id, line.product_name)
            except ProductNotFound:
                # The shelf does not hold it yet, and the shelf may not change while the shop is
                # open: the order carries the typed name and the delivery decides the product.
                product = None
            wanted.append((product, line.quantity, line.product_name))
    else:
        for product in ctx.db.scalars(select(Product).where(Product.shop_id == ctx.shop.id)):
            if product.is_active and product.stock_qty <= (product.reorder_level or LOW_STOCK_THRESHOLD):
                wanted.append((product, max(1, (product.reorder_level or LOW_STOCK_THRESHOLD) * 2 - product.stock_qty), product.name))
    if not wanted:
        return ToolResult(reply=messages.draft_order_empty(language=ctx.language), data={"lines": []})

    draft = []
    for product, quantity, typed_name in wanted:
        if named is not None:
            supplier = named
            price = _supplier_rate(ctx, named, product) if product is not None else None
        elif product is not None:
            supplier, price = _supplier_choice(ctx, product)
        else:
            supplier, price = None, None
        draft.append(
            {
                "product_id": product.id if product is not None else None,
                "product_name": product.name if product is not None else typed_name.strip(),
                "unit": (product.unit or "") if product is not None else "",
                "quantity": quantity,
                "unit_price_paise": int(price) if price is not None else 0,
                "supplier_id": supplier.id if supplier else None,
                "supplier_name": supplier.name if supplier else "",
            }
        )
    if ctx.session is not None:
        ctx.session.supplier_cart = draft
    total = sum(int(line["unit_price_paise"]) * int(line["quantity"]) for line in draft)
    lines = [f"{line['product_name']} {formatting.spoken_count(int(line['quantity']), ctx.language)}" for line in draft]
    supplier_name = draft[0]["supplier_name"] if draft and all(line["supplier_name"] == draft[0]["supplier_name"] for line in draft) else ""
    return ToolResult(
        reply=messages.read_back_draft_order(
            supplier=supplier_name, lines=lines, total_paise=total, language=ctx.language
        ),
        data={"lines": draft, "total_paise": total},
    )


def _edit_order(ctx: ToolContext, args: EditOrderArgs) -> ToolResult:
    cart = [dict(line) for line in ctx.session.supplier_cart]
    if not cart:
        return ToolResult(reply=messages.draft_order_empty(language=ctx.language))
    try:
        product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name, active_only=False)
    except ProductNotFound:
        product = None
    wanted = (args.product_name or "").strip().lower()
    kept: list[dict[str, Any]] = []
    touched = False
    for line in cart:
        matches = line.get("product_id") == product.id if product is not None else (
            wanted and wanted in str(line.get("product_name") or "").lower()
        )
        if matches:
            touched = True
            if args.quantity == 0:
                continue
            line["quantity"] = args.quantity
        kept.append(line)
    if not touched and args.quantity > 0:
        supplier, price = (_supplier_choice(ctx, product) if product is not None else (None, None))
        kept.append(
            {
                "product_id": product.id if product is not None else None,
                "product_name": product.name if product is not None else args.product_name.strip(),
                "unit": (product.unit or "") if product is not None else "",
                "quantity": args.quantity,
                "unit_price_paise": int(price) if price is not None else 0,
                "supplier_id": supplier.id if supplier else None,
                "supplier_name": supplier.name if supplier else "",
            }
        )
    ctx.session.supplier_cart = kept
    return ToolResult(
        reply=messages.draft_line_set(product=args.product_name, quantity=args.quantity, language=ctx.language),
        data={"lines": kept},
    )


def _preflight_send_order(ctx: ToolContext, args: SendOrderArgs) -> str:
    cart = [dict(line) for line in ctx.session.supplier_cart]
    if not cart:
        raise InvalidQuantity("The order is empty")
    lines = [f"{line['product_name']} {formatting.spoken_count(int(line['quantity']), ctx.language)}" for line in cart]
    total = sum(int(line["unit_price_paise"]) * int(line["quantity"]) for line in cart)
    return messages.read_back_draft_order(
        supplier=cart[0]["supplier_name"], lines=lines, total_paise=total, language=ctx.language
    )


def _send_order(ctx: ToolContext, args: SendOrderArgs) -> ToolResult:
    from app.engine.idempotency import emit
    from app.services import supplier_channel, supplier_orders

    cart = [dict(line) for line in ctx.session.supplier_cart]
    if not cart:
        raise InvalidQuantity("The order is empty")
    by_supplier: dict[int, list[dict]] = {}
    for line in cart:
        if not line.get("supplier_id"):
            raise SupplierNotFound(
                messages.draft_needs_supplier(language=ctx.language),
                spoken=messages.draft_needs_supplier(language=ctx.language),
            )
        by_supplier.setdefault(int(line["supplier_id"]), []).append(
            {
                "product_id": line.get("product_id"),
                "name": line["product_name"],
                "unit": line.get("unit") or "",
                "qty": int(line["quantity"]),
                "cost_paise": int(line["unit_price_paise"]),
            }
        )
    sent: list[str] = []
    total_all = 0
    dispatched = True
    for supplier_id, lines in by_supplier.items():
        supplier = ctx.db.get(Supplier, supplier_id)
        order = supplier_orders.create_draft(ctx.db, ctx.shop, supplier=supplier, lines=lines, note=args.note)
        supplier_channel.dispatch_order(ctx.db, shop=ctx.shop, order=order)
        # "logged" means the mailer wrote the whole message to the log because no SMTP host is set
        # yet: the order has left the shop's workflow, and only the transport is missing.
        if order.dispatch_status not in {"sent", "logged"}:
            dispatched = False
            emit(
                ctx.db,
                shop_id=ctx.shop.id,
                event_type="supplier_order_retry",
                payload={"purchase_order_id": order.id},
            )
        sent.append(supplier.name)
        total_all += order.total_paise
    ctx.db.commit()
    ctx.session.supplier_cart = []
    return ToolResult(
        reply=messages.supplier_order_sent(
            supplier=", ".join(dict.fromkeys(sent)),
            total_paise=total_all,
            dispatched=dispatched,
            language=ctx.language,
        ),
        data={"suppliers": sent, "total_paise": total_all, "dispatched": dispatched},
        status="saved",
    )


def _same_product(left: str, right: str) -> bool:
    a = (left or "").strip().lower()
    b = (right or "").strip().lower()
    return bool(a and b) and (a == b or a in b or b in a)


def _open_invoice_for(ctx: ToolContext, name: str):
    """The bill this delivery is for: the supplier the owner named, else the only one waiting."""
    if name.strip():
        supplier = supplier_channel.match_supplier(ctx.db, ctx.shop.id, name)
        invoice = supplier_channel.latest_invoice(ctx.db, ctx.shop.id, supplier.id)
        if invoice is None:
            return supplier, None
        return supplier, invoice
    waiting = supplier_channel.open_invoices(ctx.db, ctx.shop.id)
    suppliers = {invoice.supplier_id for invoice in waiting}
    if len(suppliers) == 1:
        invoice = waiting[-1]
        return ctx.db.get(Supplier, invoice.supplier_id), invoice
    return None, None


def _delivery_is_expected(ctx: ToolContext, product_name: str) -> bool:
    """Goods arriving against an order that was actually sent to a supplier.

    Everything else that moves the shelf is closed-shop work. Without this the model could read "add
    20 packets of biscuits to my stock" as a delivery and edit the catalogue under an open counter.
    """
    from app.models import PurchaseOrder, PurchaseOrderItem

    rows = ctx.db.execute(
        select(PurchaseOrderItem.id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .join(Product, Product.id == PurchaseOrderItem.product_id)
        .where(
            PurchaseOrder.shop_id == ctx.shop.id,
            PurchaseOrder.status == "sent",
            Product.name == product_name,
        )
    ).first()
    return rows is not None


def _preflight_supplier_delivery(ctx: ToolContext, args: ReceiveDeliveryArgs) -> str:
    """Read back what will be stocked before anything moves."""
    if args.product_name and args.quantity and not args.lines:
        return _preflight_stock_update(
            ctx,
            UpdateStockArgs(product_name=args.product_name, quantity=args.quantity, mode="add"),
            delivery=_delivery_is_expected(ctx, args.product_name),
        )
    supplier, invoice = _open_invoice_for(ctx, args.supplier_name)
    if invoice is None or supplier is None:
        if not args.lines:
            return messages.no_delivery_waiting(language=ctx.language)
        return messages.delivery_readback(
            supplier=args.supplier_name.strip(),
            items=len(args.lines),
            total_paise=sum(line.quantity * line.unit_cost_paise for line in args.lines),
            language=ctx.language,
        )
    lines = supplier_bills.annotate(ctx.db, invoice)
    total = sum(int(line.get("quantity") or 0) * int(line.get("unit_cost_paise") or 0) for line in lines)
    for correction in args.lines:
        row = next((line for line in lines if _same_product(line["product_name"], correction.product_name)), None)
        if row is not None:
            total += correction.quantity * int(row.get("unit_cost_paise") or 0)
            total -= int(row.get("quantity") or 0) * int(row.get("unit_cost_paise") or 0)
    return messages.delivery_readback(
        supplier=supplier.name, items=len(lines), total_paise=max(total, 0), language=ctx.language
    )


def _receive_delivery(ctx: ToolContext, args: ReceiveDeliveryArgs) -> ToolResult:
    """The goods arrived: reconcile the bill, ask the one retail price the shelf is missing, write once."""
    from app.agent import drafts

    if args.product_name and args.quantity and not args.lines:
        return _update_stock(
            ctx,
            UpdateStockArgs(product_name=args.product_name, quantity=args.quantity, mode="add"),
            delivery=_delivery_is_expected(ctx, args.product_name),
        )
    supplier, invoice = _open_invoice_for(ctx, args.supplier_name)
    if supplier is None:
        if args.lines:
            # A delivery with no bill and no supplier name: the owner has to say whose it is.
            raise SupplierNotFound(messages.supplier_unknown(language=ctx.language), name=args.supplier_name)
        return ToolResult(reply=messages.no_delivery_waiting(language=ctx.language), status="answer")
    if invoice is None:
        if not args.lines:
            return ToolResult(
                reply=messages.no_delivery_waiting(language=ctx.language),
                data={"supplier": supplier.name},
                status="answer",
            )
        # No bill: the owner is reading the parchi out loud. It becomes a bill at those rates.
        from app.services.vision import BillLine, SupplierBill

        scan = SupplierBill(
            items=[
                BillLine(
                    product_name=line.product_name,
                    quantity=line.quantity,
                    unit_cost_paise=line.unit_cost_paise,
                )
                for line in args.lines
            ],
            total_paise=sum(line.quantity * line.unit_cost_paise for line in args.lines),
        )
        invoice = supplier_bills.store_invoice(ctx.db, shop=ctx.shop, supplier=supplier, scan=scan, raw_text=args.note)
    lines = supplier_bills.annotate(ctx.db, invoice)
    for line in lines:
        line["unit_cost_paise"] = int(line.get("unit_cost_paise") or 0)
    for correction in args.lines:
        row = next((line for line in lines if _same_product(line["product_name"], correction.product_name)), None)
        if row is None:
            lines.append(
                {
                    "product_name": correction.product_name.strip(),
                    "quantity": correction.quantity,
                    "unit_label": "",
                    "unit_cost_paise": correction.unit_cost_paise,
                    "product_id": None,
                }
            )
            continue
        row["quantity"] = correction.quantity
        if correction.unit_cost_paise:
            row["unit_cost_paise"] = correction.unit_cost_paise
    prices = {price.product_name.strip().lower(): price.price_paise for price in args.new_prices}
    for line in lines:
        if line.get("product_id") and not int(line.get("unit_cost_paise") or 0):
            usual = supplier_channel.usual_price(
                ctx.db, supplier.id, int(line["product_id"])
            )
            if usual:
                line["unit_cost_paise"] = usual
    missing: list[dict] = []
    for line in lines:
        if line.get("product_id"):
            continue
        stated = prices.get(line["product_name"].strip().lower())
        if stated:
            product = supplier_bills.create_new_product(
                ctx.db, ctx.shop, name=line["product_name"].strip(), retail_price_paise=stated
            )
            line["product_id"] = product.id
        else:
            missing.append(line)
    if missing:
        drafts.put(
            ctx.db,
            ctx.shop.id,
            "delivery_stock_in",
            {"invoice_id": invoice.id, "supplier": supplier.name, "lines": lines, "missing": missing, "note": args.note},
        )
        ctx.db.commit()
        return ToolResult(
            reply=messages.retail_price_needed(product=missing[0]["product_name"], language=ctx.language),
            data={"supplier": supplier.name, "invoice_id": invoice.id, "waiting_for": missing[0]["product_name"]},
            status="answer",
        )
    unpriced = next((line for line in lines if int(line.get("unit_cost_paise") or 0) <= 0), None)
    if unpriced is not None:
        drafts.put(
            ctx.db,
            ctx.shop.id,
            "delivery_stock_in",
            {"invoice_id": invoice.id, "supplier": supplier.name, "lines": lines, "missing": [], "note": args.note},
        )
        ctx.db.commit()
        return ToolResult(
            reply=messages.retail_rate_needed(product=unpriced["product_name"], language=ctx.language),
            data={"supplier": supplier.name, "invoice_id": invoice.id, "waiting_for": unpriced["product_name"]},
            status="answer",
        )
    invoice.items = lines
    ctx.db.commit()
    result = supplier_bills.commit(
        ctx.db, shop=ctx.shop, supplier=supplier, invoice=invoice, lines=lines, note=args.note
    )
    drafts.mark(ctx.db, ctx.shop.id, "delivery_stock_in", "confirmed")
    ctx.db.commit()
    warnings = [w for w in (supplier_bills.margin_warning(ctx.db, ctx.shop.id, line) for line in lines) if w]
    reply = messages.delivery_received(
        supplier=supplier.name,
        items=len(lines),
        total_paise=result["total_paise"],
        language=ctx.language,
    )
    if warnings:
        reply = f"{reply} {messages.margin_low(lines=warnings, language=ctx.language)}"
    return ToolResult(reply=reply, data=result, status="saved")


def _set_delivery_price(ctx: ToolContext, args: SetDeliveryPriceArgs) -> ToolResult:
    """The retail price for the one new item the shelf was missing; commits when none are left."""
    from app.agent import drafts

    payload = drafts.payload_for(ctx.db, ctx.shop.id, "delivery_stock_in")
    if not payload:
        return ToolResult(reply=messages.no_delivery_waiting(language=ctx.language), status="answer")
    lines = list(payload.get("lines") or [])
    target = next((line for line in lines if _same_product(line["product_name"], args.product_name)), None)
    if target is None or target.get("product_id"):
        return ToolResult(reply=messages.retail_price_needed(product=args.product_name, language=ctx.language), status="answer")
    product = supplier_bills.create_new_product(
        ctx.db, ctx.shop, name=target["product_name"].strip(), retail_price_paise=args.price_paise
    )
    target["product_id"] = product.id
    missing = [line for line in lines if not line.get("product_id")]
    if missing:
        payload["lines"] = lines
        payload["missing"] = missing
        drafts.put(ctx.db, ctx.shop.id, "delivery_stock_in", payload)
        ctx.db.commit()
        return ToolResult(
            reply=messages.retail_price_needed(product=missing[0]["product_name"], language=ctx.language),
            status="answer",
        )
    invoice = ctx.db.get(SupplierInvoice, int(payload.get("invoice_id") or 0))
    supplier = ctx.db.get(Supplier, invoice.supplier_id) if invoice else None
    if invoice is None or supplier is None or invoice.shop_id != ctx.shop.id:
        drafts.mark(ctx.db, ctx.shop.id, "delivery_stock_in", "cancelled")
        ctx.db.commit()
        return ToolResult(reply=messages.no_delivery_waiting(language=ctx.language), status="answer")
    invoice.items = lines
    ctx.db.commit()
    result = supplier_bills.commit(
        ctx.db, shop=ctx.shop, supplier=supplier, invoice=invoice, lines=lines, note=str(payload.get("note") or "")
    )
    drafts.mark(ctx.db, ctx.shop.id, "delivery_stock_in", "confirmed")
    ctx.db.commit()
    return ToolResult(
        reply=messages.delivery_received(
            supplier=supplier.name, items=len(lines), total_paise=result["total_paise"], language=ctx.language
        ),
        data=result,
        status="saved",
    )


# ---- inbox -----------------------------------------------------------------------------------


def _inbox_items(ctx: ToolContext) -> list[dict]:
    from app.backoffice import inbox as backoffice

    return backoffice.list_inbox(ctx.db, ctx.shop.id)


def _next_item(ctx: ToolContext, args: NoArgs) -> ToolResult:
    """Read the next supplier message out loud, one at a time; a message already read is not read again."""
    from app.backoffice import inbox as backoffice

    items = _inbox_items(ctx)
    if not items:
        return ToolResult(reply=messages.inbox_empty(ctx.language), data={"items": []})
    fresh = backoffice.take_fresh(ctx.db, ctx.shop.id, limit=1)
    first = fresh[0] if fresh else items[0]
    return ToolResult(
        reply=messages.inbox_item(index=1, total=len(items), prompt=first["prompt"], language=ctx.language),
        data={"items": items},
    )


def _heard_item(ctx: ToolContext, args: InboxItemArgs) -> dict | None:
    """The message the owner just heard; the oldest one only when nothing has been read yet."""
    from app.backoffice import inbox as backoffice

    items = _inbox_items(ctx)
    if args.item_id:
        return next((item for item in items if item["id"] == args.item_id), None)
    heard = backoffice.last_heard(ctx.db, ctx.shop.id)
    if heard is not None:
        return next((item for item in items if item["id"] == str(heard.id)), None)
    return items[0] if items else None


def _approve_item(ctx: ToolContext, args: InboxItemArgs) -> ToolResult:
    from app.backoffice import inbox as backoffice

    chosen = _heard_item(ctx, args)
    if chosen is None:
        if args.item_id:
            raise MeghnaError("That recommendation is gone", code="inbox_gone")
        return ToolResult(reply=messages.inbox_empty(ctx.language))
    result = backoffice.answer(ctx.db, ctx.shop, chosen["id"], approve=True)
    return ToolResult(
        reply=messages.inbox_approved(prompt=chosen["prompt"], language=ctx.language),
        data={"answer": result},
    )


def _reject_item(ctx: ToolContext, args: InboxItemArgs) -> ToolResult:
    from app.backoffice import inbox as backoffice

    chosen = _heard_item(ctx, args)
    if chosen is None:
        return ToolResult(reply=messages.inbox_empty(ctx.language))
    backoffice.answer(ctx.db, ctx.shop, chosen["id"], approve=False)
    return ToolResult(reply=messages.inbox_rejected(ctx.language))


# ---- idle entry points -----------------------------------------------------------------------


def _enter(ctx: ToolContext, mode: str, extra: str = "") -> ToolResult:
    if ctx.session is not None:
        ctx.session.mode = mode
        ctx.session.cart = []
    reply = extra or messages.mode_entered(label=modes_label(mode, ctx.language), language=ctx.language)
    return ToolResult(reply=reply, data={"mode": mode})


def modes_label(mode: str, language: Language) -> str:
    from app.engine import modes

    return modes.label(modes.parse(mode), language)


def _open_khata(ctx: ToolContext, args: NoArgs) -> ToolResult:
    total = customers.total_credit_paise(ctx.db, ctx.shop.id)
    reply = messages.mode_entered(label=modes_label("KHATA", ctx.language), language=ctx.language)
    if total:
        debtors = [(c.name, customers.outstanding_paise(ctx.db, c)) for c in customers.debtors(ctx.db, ctx.shop.id)]
        reply = f"{reply} {messages.outstanding_summary(total_paise=total, debtors=debtors, language=ctx.language)}"
    return _enter(ctx, "KHATA", extra=reply)


def _open_inbox(ctx: ToolContext, args: NoArgs) -> ToolResult:
    """How many supplier messages are waiting — the count, and the first one if it is still unread."""
    from app.backoffice import inbox as backoffice

    items = _inbox_items(ctx)
    if not items:
        return _enter(ctx, "INBOX", extra=messages.inbox_empty(ctx.language))
    fresh = backoffice.take_fresh(ctx.db, ctx.shop.id, limit=1)
    reply = messages.inbox_count(total=len(items), language=ctx.language)
    if fresh:
        reply = f"{reply} {messages.inbox_item(index=1, total=len(items), prompt=fresh[0]['prompt'], language=ctx.language)}"
    return _enter(ctx, "INBOX", extra=reply)


def _order_from_supplier(ctx: ToolContext, args: NoArgs) -> ToolResult:
    return _enter(ctx, "SUPPLIER_ORDER")


def _go_mode(mode: str):
    def run(ctx: ToolContext, args: NoArgs) -> ToolResult:
        return _enter(ctx, mode)

    return run


def _morning_brief(ctx: ToolContext, args: NoArgs) -> ToolResult:
    summary = analytics.today_summary(ctx.db, ctx.shop.id)
    low = analytics.dashboard(ctx.db, ctx.shop.id).low_stock
    items = _inbox_items(ctx)
    return ToolResult(
        reply=messages.brief_reply(
            sales_paise=summary.total_paise,
            sales_count=summary.count,
            low_stock_names=[item.product_name for item in low[:3]],
            inbox=len(items),
            language=ctx.language,
        ),
        data={"today_paise": summary.total_paise, "sales_count": summary.count},
    )


def _help(ctx: ToolContext, args: NoArgs) -> ToolResult:
    mode = getattr(ctx.session, "mode", "IDLE") if ctx.session is not None else "IDLE"
    from app.engine import modes

    return ToolResult(reply=messages.help_text(mode=str(mode), language=ctx.language), data={"mode": str(mode)})


def _confirm(ctx: ToolContext, args: NoArgs) -> ToolResult:
    return ToolResult(reply=messages.confirmation_not_understood(ctx.language))


def _decline(ctx: ToolContext, args: NoArgs) -> ToolResult:
    """The owner said no to what was read back: drop the parked step, write nothing, keep the bill."""
    if ctx.session is not None:
        ctx.session.pending = None
        ctx.session.proposal_id = None
    return ToolResult(reply=messages.read_back_dropped(ctx.language))


def _back_to_idle(ctx: ToolContext, args: NoArgs) -> ToolResult:
    if ctx.session is not None:
        ctx.session.mode = "IDLE"
    return ToolResult(reply=messages.mode_entered(label=modes_label("IDLE", ctx.language), language=ctx.language))


SPEC_TOOLS: dict[str, ToolSpec] = {
    "confirm": ToolSpec(name="confirm", description="Read-only. The owner agreed to what was just read back. Say yes.", args_model=NoArgs, run=_confirm),
    "reject": ToolSpec(name="reject", description="Read-only. The owner said no to what was just read back. Nothing is written; the bill stays on the counter.", args_model=NoArgs, run=_decline),
    "back_to_idle": ToolSpec(name="back_to_idle", description="Leave the current mode and go back to the shop.", args_model=NoArgs, run=_back_to_idle),
    "help": ToolSpec(name="help", description="Read-only. What the owner can say right now.", args_model=NoArgs, run=_help),
    "create_shop": ToolSpec(name="create_shop", description="Name the shop, its owner and address.", args_model=CreateShopArgs, run=_create_shop),
    "set_language": ToolSpec(name="set_language", description="Set the shop's speaking language: hi, en or mr.", args_model=SetLanguageArgs, run=_set_language),
    "add_product": ToolSpec(
        name="add_product",
        description=(
            "Put something new on the shop's own selling shelf: its unit and the price she sells it "
            "at, in paise. This is the catalogue she sells from — a supplier's list, a supplier's "
            "rate or an order to a supplier is a different tool, and a supplier name in the sentence "
            "does not belong here."
        ),
        args_model=AddProductArgs, run=_add_product, requires_confirmation=True, preflight=_preflight_new_product,
    ),
    "update_product": ToolSpec(name="update_product", description="Rename a product or change its unit.", args_model=UpdateProductArgs, run=_update_product),
    "set_price": ToolSpec(
        name="set_price",
        description="Change what a product sells for, in paise.",
        args_model=ChangePriceArgs, run=_change_price, requires_confirmation=True, preflight=_preflight_price_change,
    ),
    "add_alias": ToolSpec(name="add_alias", description="Teach another name the owner uses for a product.", args_model=AddAliasArgs, run=_add_alias),
    "disable_product": ToolSpec(name="disable_product", description="Take a product off the list.", args_model=DisableProductArgs, run=_disable_product),
    "add_supplier": ToolSpec(
        name="add_supplier",
        description=(
            "File a supplier she buys stock from — a name and a phone number, so orders and dues can "
            "reach them. Not for a product (that is add_product), not for a customer who owes money "
            "(that is the khata), and not for a fact to remember (remember_note)."
        ),
        args_model=AddSupplierArgs, run=_add_supplier,
    ),
    "update_supplier": ToolSpec(name="update_supplier", description="Change a supplier's phone or note.", args_model=UpdateSupplierArgs, run=_update_supplier),
    "link_product_supplier": ToolSpec(name="link_product_supplier", description="Say which supplier sells a product and at what price, in paise.", args_model=LinkSupplierArgs, run=_link_supplier),
    "receive_delivery": ToolSpec(
        name="receive_delivery",
        description=(
            "Use when a supplier's goods have arrived (or the owner reads the parchi out loud). "
            "Reconciles what came against the bill that is waiting, records corrections such as "
            "'do peti kam aayi', and stocks it. A new item needs its selling price, asked once. "
            "Empty lines means exactly what the bill says; a single product and quantity is a "
            "plain stock-in with no bill."
        ),
        args_model=ReceiveDeliveryArgs, run=_receive_delivery, requires_confirmation=True, preflight=_preflight_supplier_delivery,
    ),
    "set_delivery_price": ToolSpec(
        name="set_delivery_price",
        description=(
            "Sets the selling price of the one new item a waiting delivery asked about, then stocks "
            "the delivery. Use only after receive_delivery asked for that price."
        ),
        args_model=SetDeliveryPriceArgs, run=_set_delivery_price, requires_confirmation=True,
    ),
    "adjust_stock": ToolSpec(
        name="adjust_stock",
        description="Set the counted quantity, or record damage, after a read-back.",
        args_model=AdjustStockArgs, run=_adjust_stock, requires_confirmation=True, preflight=_preflight_adjust,
    ),
    "check_stock": ToolSpec(name="check_stock", description="Read-only. How much of a product is on the shelf.", args_model=CheckStockArgs, run=_check_stock),
    "start_sale": ToolSpec(
        name="start_sale",
        description=(
            "Open a bill for goods leaving the shop — 'ek kilo cheeni bech do', 'bill shuru karo', "
            "'naya customer aaya', 'counter kholo'. Put every item she named into items, with the "
            "payment mode when she said cash, upi or khata; with no item named yet, open the bill "
            "empty and ask what to add. The goods are in stock and are being sold: buying them in, "
            "receiving them or ordering them from a supplier is not this tool."
        ),
        args_model=StartSaleArgs,
        run=_start_sale,
    ),
    "add_item": ToolSpec(name="add_item", description="Put a product and quantity on the open bill.", args_model=CartAddArgs, run=_add_item),
    "remove_item": ToolSpec(name="remove_item", description="Take a product off the open bill, or lower its quantity.", args_model=CartRemoveArgs, run=_remove_item),
    "set_quantity": ToolSpec(name="set_quantity", description="A restated count for a line on the open bill: bill exactly that many, whatever it said before.", args_model=CartSetArgs, run=_set_quantity),
    "read_total": ToolSpec(name="read_total", description="Read-only. What the open bill says so far.", args_model=NoArgs, run=_read_total),
    "take_payment": ToolSpec(
        name="take_payment",
        description="Close the bill: how it is paid, and any khata charge, after a read-back.",
        args_model=TakePaymentArgs, run=_take_payment, requires_confirmation=True, preflight=_preflight_take_payment,
    ),
    "cancel_sale": ToolSpec(name="cancel_sale", description="Throw away the open bill — the owner said to leave it.", args_model=NoArgs, run=_cancel_sale),
    "scan_catalog": ToolSpec(
        name="scan_catalog",
        description="Read a shelf or carton through the camera, then offer the batch for one yes.",
        args_model=NoArgs,
        run=_scan_catalog,
    ),
    "check_cash": ToolSpec(
        name="check_cash",
        description="Count the notes the customer handed over on the camera, then read the change back.",
        args_model=NoArgs,
        run=_check_cash,
    ),
    "scan_supplier": ToolSpec(
        name="scan_supplier",
        description="Read a supplier's visiting card or bill through the camera, then offer the name and number for one yes.",
        args_model=NoArgs,
        run=_scan_supplier,
    ),
    "add_catalog_batch": ToolSpec(
        name="add_catalog_batch",
        description="Add every item read off a shelf photo to stock, after one read-back. Not offered to the planner.",
        args_model=AddCatalogBatchArgs,
        run=_add_catalog_batch,
        requires_confirmation=True,
        preflight=_preflight_catalog_batch,
    ),
    "add_customer": ToolSpec(name="add_customer", description="Add a customer with a phone.", args_model=AddCustomerArgs, run=_add_customer),
    "add_credit": ToolSpec(
        name="add_credit",
        description=(
            "Put an amount on a customer's khata for goods handed over earlier, after a read-back. "
            "Not for goods in this turn: 'teen maggi udhaar likh do' is a sale with payment_mode credit. "
            "The amount must be one she said, or the goods' own price — never the balance he already "
            "owes: a promise to pay ('kal de dega', '13 tareekh ko') with no figure is remember_note."
        ),
        args_model=AddCreditArgs, run=_add_credit, requires_confirmation=True, preflight=_preflight_add_credit,
    ),
    "record_payment": ToolSpec(
        name="record_payment",
        description="The customer paid some of what they owe, after a read-back.",
        args_model=CreditPaymentArgs, run=_record_credit_payment, requires_confirmation=True, preflight=_preflight_credit_payment,
    ),
    "read_balance": ToolSpec(name="read_balance", description="Read-only. What a customer owes, the shop's total credit, or with a period who paid on the khata today and whose khata grew today.", args_model=CustomerOutstandingArgs, run=_read_balance),
    # What the shop remembers: knowledge only, never a ledger. The three descriptions below are the
    # boundary the eval grades, so each says what the tool is *not* for as well as what it is.
    "remember_note": ToolSpec(
        name="remember_note",
        description=(
            "Keep a fact the owner wants the shop to remember — a supplier's habit, where something "
            "is kept, a rule she works by, a name, a schedule ('Sharma ji se aata aata hai', 'dukaan "
            "7 baje khulti hai'). Knowledge only: it moves no stock, takes no money, changes no "
            "price and sends no order. A sale, a khata entry, a price or a supplier order has its own "
            "tool even when she says 'yaad rakhna' in the same breath. Nor is it the place for a "
            "record: a supplier's name with a phone number is add_supplier, a new item with a price "
            "is add_product, a customer's number is add_customer, however the sentence opens."
        ),
        args_model=RememberArgs, run=_remember,
    ),
    "recall_notes": ToolSpec(
        name="recall_notes",
        description=(
            "Read-only. Look up what the shop was told to remember, by meaning and by words. Use for "
            "'kya yaad hai', 'who supplies the flour', 'where did I keep…', 'do you remember'. Not for "
            "what can be counted or read from the books: sales, khata balances, stock, prices and "
            "supplier dues come from their own read tools."
        ),
        args_model=RecallArgs, run=_recall,
    ),
    "forget_note": ToolSpec(
        name="forget_note",
        description=(
            "Drop a remembered fact ('yeh bhool jao', 'ab yaad mat rakho'). It retires one note and "
            "nothing else — it cannot undo a sale, delete a product or clear a khata, which are their "
            "own tools."
        ),
        args_model=ForgetArgs, run=_forget,
    ),
    "draft_order": ToolSpec(name="draft_order", description="Build a supplier order from what is running low, or from items and a supplier the owner named. Goods for the shop's own shelf — never an order a customer leaves.", args_model=DraftOrderArgs, run=_draft_order),
    "edit_order": ToolSpec(name="edit_order", description="Change a quantity on the open supplier order.", args_model=EditOrderArgs, run=_edit_order),
    "send_order": ToolSpec(
        name="send_order",
        description="Send the open supplier order, after a read-back.",
        args_model=SendOrderArgs, run=_send_order, requires_confirmation=True, preflight=_preflight_send_order,
    ),
    "place_order": ToolSpec(
        name="place_order",
        description=(
            "Keep an order for a person — '<name> ke liye do kilo cheeni' — after a read-back: the "
            "goods stay on the shelf until they are delivered. Never a supplier order."
        ),
        args_model=PlaceOrderArgs, run=_place_order, requires_confirmation=True, preflight=_preflight_order,
    ),
    "list_orders": ToolSpec(
        name="list_orders",
        description="Read-only. The customer orders still waiting to be collected or delivered.",
        args_model=ListOrdersArgs, run=_list_orders,
    ),
    "deliver_order": ToolSpec(
        name="deliver_order",
        description="Hand a waiting customer order over; the stock leaves the shelf now.",
        args_model=DeliverOrderArgs, run=_deliver_order, requires_confirmation=True, preflight=_preflight_delivery,
    ),
    "next_item": ToolSpec(name="next_item", description="Supplier inbox. Read the next waiting supplier message out loud, one at a time. A message already read out is not read again.", args_model=NoArgs, run=_next_item),
    "approve": ToolSpec(name="approve", description="Supplier inbox. The owner agreed to the supplier message they just heard: send or accept it.", args_model=InboxItemArgs, run=_approve_item),
    "morning_brief": ToolSpec(name="morning_brief", description="Read-only. Today's sales, low stock and waiting suggestions in one breath.", args_model=NoArgs, run=_morning_brief),
    "open_khata": ToolSpec(name="open_khata", description="Go to the khata.", args_model=NoArgs, run=_open_khata),
    "open_inbox": ToolSpec(name="open_inbox", description="Supplier inbox. How many supplier messages are waiting for an answer, plus the first unread one. Not the owner's notes: recall_notes is for what the owner asked to remember.", args_model=NoArgs, run=_open_inbox),
    "reject_inbox_item": ToolSpec(name="reject_inbox_item", description="Supplier inbox. The owner does not want the supplier message they just heard; drop it.", args_model=InboxItemArgs, run=_reject_item),
    "order_from_supplier": ToolSpec(
        name="order_from_supplier",
        description=(
            "Begin a purchase order to a supplier: goods going out to be bought in. Never a sale "
            "(goods leaving the counter), never a customer's order kept for them (place_order), and "
            "never the catalogue — goods reach the selling shelf on receive_delivery, not here."
        ),
        args_model=NoArgs, run=_order_from_supplier,
    ),
    "go_catalog": ToolSpec(name="go_catalog", description="Go to the catalogue.", args_model=NoArgs, run=_go_mode("CATALOG")),
    "go_suppliers": ToolSpec(name="go_suppliers", description="Go to the suppliers.", args_model=NoArgs, run=_go_mode("SUPPLIERS")),
    "go_stock": ToolSpec(name="go_stock", description="Go to stock.", args_model=NoArgs, run=_go_mode("STOCK")),
    "ask_price": ToolSpec(name="ask_price", description="Read-only. What a product sells for.", args_model=LookupPriceArgs, run=_lookup_price),
    "sales_by_item": ToolSpec(
        name="sales_by_item",
        description=(
            "Read-only. How much of an item went out, as a quantity and rupees, today or the last seven "
            "days; with no product named it lists the best sellers. Use for 'kitna bik gaya', 'aaj "
            "sabse zyada kya bika', 'how many tomatoes did we sell today', 'did the milk move'."
        ),
        args_model=SalesByItemArgs,
        run=_sales_by_item,
    ),
    "low_stock": ToolSpec(
        name="low_stock",
        description=(
            "Read-only. Which items are running low, named, with how many are left. Use for 'kya kam ho "
            "gaya hai', 'which items are low', 'what should I reorder'."
        ),
        args_model=NoArgs,
        run=_low_stock,
    ),
    "list_suppliers": ToolSpec(
        name="list_suppliers",
        description=(
            "Read-only. Name the suppliers this shop has saved, with their numbers. Use for 'mere "
            "supplier kaun hain', 'who are my suppliers', 'supplier list'."
        ),
        args_model=NoArgs,
        run=_list_suppliers,
    ),
    "open_shop": ToolSpec(
        name="open_shop",
        description="Open the counter for the day so sales are allowed again.",
        args_model=NoArgs,
        run=_open_shop,
        requires_confirmation=True,
        preflight=_preflight_open_shop,
    ),
    "close_shop": ToolSpec(
        name="close_shop",
        description="Shut the counter for the day, after a read-back that names anything unfinished.",
        args_model=NoArgs,
        run=_close_shop,
        requires_confirmation=True,
        preflight=_preflight_close_shop,
    ),
}

# The planner sees the spec table plus the onboarding script's two tools, the invoice route's hidden
# purchase tool, the shop report, and the reads/writes that live in a mode rather than in the spec's
# own table (supplier dues and payment in SUPPLIERS, price change and expiry in STOCK, reorder in
# SUPPLIER_ORDER).
TOOLS = dict(SPEC_TOOLS)
for _name in (
    "setup_status",
    "setup_add_stock",
    "setup_finish",
    "record_purchase",
    "get_shop_info",
    "supplier_dues",
    "pay_supplier",
    "expiry_check",
    "reorder_suggest",
):
    if _name in LEGACY_TOOLS:
        TOOLS[_name] = LEGACY_TOOLS[_name]
