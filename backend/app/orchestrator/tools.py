"""Typed tool registry. A model can only name a tool that lives here, with arguments validated here."""

import logging
from dataclasses import dataclass
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import formatting, messages, spoken
from app.config import get_settings
from app.models import Shop
from app.schemas import Language
from app.services import catalog, customers, insights, inventory, orders as order_service, purchases, sales, setup, shops
from app.services.errors import CreditOverpaid, CustomerRequired, MeghnaError, SupplierNotFound, SupplierOverpaid
from app.services.setup import SetupNeedsStock

logger = logging.getLogger(__name__)

LOW_STOCK_THRESHOLD = 5


@dataclass(frozen=True)
class ToolContext:
    db: Session
    shop: Shop
    language: Language
    transcript: str


@dataclass(frozen=True)
class ToolResult:
    reply: str
    data: dict[str, Any] | None = None
    status: str = "answer"


class ShopInfoArgs(BaseModel):
    """No arguments: the shop is resolved from the session, never from the client."""


class RecordSaleArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Product as the worker said it")
    quantity: int = Field(default=1, ge=1, le=999, description="Whole units sold")
    payment_mode: Literal["cash", "upi", "credit"] = "cash"
    customer_name: str | None = Field(default=None, max_length=80, description="Only for credit sales")

    def describe(self) -> str:
        return f"{self.quantity} x {self.product_name} ({self.payment_mode})"


class BasketLineArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Product as the owner said it")
    quantity: int = Field(default=1, ge=1, le=999, description="Whole units sold")


class RecordBasketSaleArgs(BaseModel):
    """Several products in one sale, optionally with a khata charge, written as one transaction."""

    lines: list[BasketLineArgs] = Field(
        min_length=1,
        max_length=12,
        description="Every product in this one sale, one entry each.",
    )
    payment_mode: Literal["cash", "upi", "credit"] = "cash"
    customer_name: str | None = Field(default=None, max_length=80, description="Needed for credit")
    extra_credit_paise: int = Field(
        default=0,
        ge=0,
        le=10_000_000,
        description="Extra amount in paise to charge to that customer's khata in the same entry ('200 rupaye udhaar likh do' = 20000).",
    )


class CheckStockArgs(BaseModel):
    product_name: str = Field(min_length=1, max_length=80, description="Product as the worker said it")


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
    amount_paise: int = Field(
        gt=0,
        le=100_000_000,
        description="Amount the customer paid, in paise. Rs 1 = 100 paise; Rs 500 = 50000.",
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


class ExpiryArgs(BaseModel):
    days: int = Field(default=7, ge=0, le=365, description="Look-ahead window in days")


class ReorderArgs(BaseModel):
    """No arguments: suggestions come from stock and the last week of sales."""


class SetupItemArgs(BaseModel):
    """One thing on the shelf, exactly as the owner said it, already turned into numbers."""

    name: str = Field(min_length=1, max_length=80, description="Product name in the language the owner spoke")
    quantity: int = Field(default=0, ge=0, le=100_000, description="How much is on the shelf right now")
    unit: str = Field(default="pc", max_length=16, description="kg, g, litre, ml, packet, pc, dozen, box")
    price_paise: int = Field(
        default=0,
        ge=0,
        le=10_000_000,
        description="Selling price per unit in paise (44 rupees = 4400). Leave 0 if the owner did not say it.",
    )


class SetupStockArgs(BaseModel):
    """The items the owner just listed while the shop is being set up. One read-back covers them all."""

    items: list[SetupItemArgs] = Field(min_length=1, max_length=10)


class SetupStatusArgs(BaseModel):
    """No arguments: setup progress comes from the database and the scratchpad."""


class SetupFinishArgs(BaseModel):
    """No arguments: the shelf already holds the stock; this only opens the shop."""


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
        spoken_lines.append(
            f"{messages.spoken_count(quantity, language)} {_spoken_unit(product, language)} "
            f"{_spoken_product(product, language)} "
            f"{formatting.format_rupees(product.price_paise * quantity, language)}"
        )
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
        reply=messages.basket_saved(count=len(rows), total_paise=total, language=ctx.language),
        status="saved",
        data={
            "basket": {
                "total_paise": total,
                "payment_mode": args.payment_mode,
                "customer_name": name or None,
                "extra_credit_paise": args.extra_credit_paise,
                "lines": [
                    {
                        "product_name": row.product_id,
                        "quantity": row.quantity,
                        "unit_price_paise": row.unit_price_paise,
                        "total_paise": row.total_paise,
                    }
                    for row in rows
                ],
            }
        },
    )


def _spoken_product(product, language: Language) -> str:
    return formatting.localised_product_name(product.name, product.name_hi, product.name_mr, language)


def _spoken_unit(product, language: Language) -> str:
    return formatting.localised_unit(product.unit, language)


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


def _preflight_stock_update(ctx: ToolContext, args: UpdateStockArgs) -> str:
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    return messages.read_back_stock(
        product=_spoken_product(product, ctx.language),
        quantity=args.quantity,
        unit=_spoken_unit(product, ctx.language),
        adding=args.mode == "add",
        language=ctx.language,
    )


def _update_stock(ctx: ToolContext, args: UpdateStockArgs) -> ToolResult:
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


def _preflight_credit_payment(ctx: ToolContext, args: CreditPaymentArgs) -> str:
    customer = customers.require_customer(ctx.db, ctx.shop.id, args.customer_name)
    owed = customers.outstanding_paise(ctx.db, customer)
    if args.amount_paise > owed:
        raise CreditOverpaid(
            f"{customer.name} owes {owed} paise; a payment of {args.amount_paise} is too much",
            customer=customer.name,
            outstanding_paise=owed,
        )
    return messages.read_back_credit_payment(
        customer=customer.name,
        amount_paise=args.amount_paise,
        remaining_paise=owed - args.amount_paise,
        language=ctx.language,
    )


def _record_credit_payment(ctx: ToolContext, args: CreditPaymentArgs) -> ToolResult:
    customer = customers.require_customer(ctx.db, ctx.shop.id, args.customer_name)
    payment, remaining = customers.record_payment(
        ctx.db,
        shop_id=ctx.shop.id,
        customer=customer,
        amount_paise=args.amount_paise,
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
    raise SupplierNotFound(f"'{supplier_name}' has no bill on record")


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
    return messages.read_back_new_product(
        product=args.product_name,
        price_paise=args.price_paise,
        stock_qty=args.stock_qty,
        unit=formatting.localised_unit(args.unit, ctx.language),
        language=ctx.language,
    )


def _add_product(ctx: ToolContext, args: AddProductArgs) -> ToolResult:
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
    product = inventory.find_product(ctx.db, ctx.shop.id, args.product_name)
    return messages.read_back_price_change(
        product=_spoken_product(product, ctx.language),
        old_price_paise=product.price_paise,
        new_price_paise=args.price_paise,
        unit=_spoken_unit(product, ctx.language),
        language=ctx.language,
    )


def _change_price(ctx: ToolContext, args: ChangePriceArgs) -> ToolResult:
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
    reply = messages.setup_progress(items_count=state["items_count"], language=ctx.language)
    if state["status"] != setup.READY:
        reply = f"{reply} {state['next_step']}"
    return ToolResult(reply=reply, data={"setup": state})


class SetupNeedsPrice(MeghnaError):
    """The owner listed items but left a price out; ask for that one price and change nothing."""


def _setup_lines(ctx: ToolContext, args: SetupStockArgs) -> list[dict[str, Any]]:
    cap = get_settings().setup_batch_max
    merged = spoken.merge_stock([item.model_dump() for item in args.items], ctx.transcript)
    lines: list[dict[str, Any]] = []
    unpriced: list[str] = []
    for item in merged[:cap]:
        name = " ".join(str(item.get("name", "")).split())[:80]
        if not name:
            continue
        price = int(item.get("price_paise") or 0)
        if price <= 0:
            unpriced.append(name)
            continue
        lines.append(
            {
                "name": name,
                "quantity": int(item.get("quantity") or 0),
                "unit": setup.normalise_unit(str(item.get("unit") or "pc")),
                "price_paise": price,
            }
        )
    if not lines:
        if unpriced:
            raise SetupNeedsPrice(messages.setup_needs_price(product=", ".join(unpriced), language=ctx.language))
        raise SetupNeedsStock(messages.setup_needs_stock(ctx.language))
    return lines


def _preflight_setup_stock(ctx: ToolContext, args: SetupStockArgs) -> str:
    lines = _setup_lines(ctx, args)
    if not lines:
        raise SetupNeedsStock(messages.setup_needs_stock(ctx.language))
    # The scratchpad holds exactly what was read back, so a restart can still repeat the question.
    setup.remember_lines(ctx.shop.id, lines)
    return messages.read_back_setup_stock(items=lines, language=ctx.language)


def _setup_add_stock(ctx: ToolContext, args: SetupStockArgs) -> ToolResult:
    lines = _setup_lines(ctx, args)
    products = setup.add_stock(ctx.db, ctx.shop, lines, ctx.language)
    state = setup.mark_collecting(ctx.db, ctx.shop, lines)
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
    count = setup.product_count(ctx.db, ctx.shop.id)
    if count == 0:
        raise SetupNeedsStock(messages.setup_needs_stock(ctx.language))
    return messages.read_back_setup_finish(items_count=count, language=ctx.language)


def _setup_finish(ctx: ToolContext, args: SetupFinishArgs) -> ToolResult:
    row = setup.finish(ctx.db, ctx.shop, ctx.language)
    return ToolResult(
        reply=messages.setup_ready(items_count=row.items_count, language=ctx.language),
        status="saved",
        data={
            "summary": f"Setup complete: {row.items_count} items on the shelf",
            "setup": setup.context(ctx.db, ctx.shop, ctx.language),
            "items_count": row.items_count,
        },
    )


TOOLS: dict[str, ToolSpec] = {
    "get_shop_info": ToolSpec(
        name="get_shop_info",
        description=(
            "Read-only. Returns the shop's name, owner, address, today's sales count and total, "
            "product count, low-stock count and outstanding customer credit. Use for questions like "
            "'aaj ka hisaab', 'how is the shop doing', 'kitni sale hui'."
        ),
        args_model=ShopInfoArgs,
        run=_get_shop_info,
    ),
    "record_sale": ToolSpec(
        name="record_sale",
        description=(
            "Records one sale line. The backend resolves the product, prices it from the database and "
            "computes the total; the worker hears a read-back and must confirm before the row is written."
        ),
        args_model=RecordSaleArgs,
        run=_record_sale,
        requires_confirmation=True,
        preflight=_preflight_sale,
    ),
    "record_basket_sale": ToolSpec(
        name="record_basket_sale",
        description=(
            "Records a sale of several products at once, and an extra khata charge if the owner asked for "
            "one, as a single transaction: stock, sale rows and the customer's balance all land together or "
            "not at all. Use it whenever more than one product is sold in the same breath, for example "
            "'Ramesh ne do packet chawal aur teen litre tel liya, uske udhaar mein do sau rupaye likh do'."
        ),
        args_model=RecordBasketSaleArgs,
        run=_record_basket,
        requires_confirmation=True,
        preflight=_preflight_basket,
    ),
    "check_stock": ToolSpec(
        name="check_stock",
        description=(
            "Read-only. How much of one product is on the shelf right now. Use for 'kitna stock hai', "
            "'kitni sugar bachi hai', 'how many soap left'."
        ),
        args_model=CheckStockArgs,
        run=_check_stock,
    ),
    "update_stock": ToolSpec(
        name="update_stock",
        description=(
            "Changes stock for one product, after a spoken read-back and confirmation. mode=add for a "
            "supplier delivery ('10 kilo cheeni aayi'), mode=set for a physical count ('stock 20 hai'). "
            "Quantity is never negative."
        ),
        args_model=UpdateStockArgs,
        run=_update_stock,
        requires_confirmation=True,
        preflight=_preflight_stock_update,
    ),
    "lookup_price": ToolSpec(
        name="lookup_price",
        description=(
            "Read-only. The price the shop charges for one product, per unit. Use for 'cheeni ka kitna "
            "hai', 'sugar ka rate', 'what is the price of soap'."
        ),
        args_model=LookupPriceArgs,
        run=_lookup_price,
    ),
    "record_credit_payment": ToolSpec(
        name="record_credit_payment",
        description=(
            "Records a payment a customer made against their outstanding credit, after a read-back and "
            "confirmation. Amount in paise. Refused if it is more than the customer owes."
        ),
        args_model=CreditPaymentArgs,
        run=_record_credit_payment,
        requires_confirmation=True,
        preflight=_preflight_credit_payment,
    ),
    "customer_outstanding": ToolSpec(
        name="customer_outstanding",
        description=(
            "Read-only. What one customer still owes, or the shop's total credit and largest balances "
            "when no name is given. Use for 'savita ka udhaar kitna hai', 'kitna udhaar baaki hai'."
        ),
        args_model=CustomerOutstandingArgs,
        run=_customer_outstanding,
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
    "place_order": ToolSpec(
        name="place_order",
        description=(
            "Takes a customer order after a spoken read-back and confirmation. Use for 'Sharma ji ke "
            "liye 2 kilo cheeni ka order'. Prices come from the list; stock does not move until delivery."
        ),
        args_model=PlaceOrderArgs,
        run=_place_order,
        requires_confirmation=True,
        preflight=_preflight_order,
    ),
    "list_orders": ToolSpec(
        name="list_orders",
        description="Read-only. Orders still to be prepared or delivered. Use for 'kaunse order baaki hain'.",
        args_model=ListOrdersArgs,
        run=_list_orders,
    ),
    "deliver_order": ToolSpec(
        name="deliver_order",
        description=(
            "Marks a customer's open order as delivered, after a read-back and confirmation, and takes "
            "the quantity out of stock. Use for 'Sharma ji ka order de diya'."
        ),
        args_model=DeliverOrderArgs,
        run=_deliver_order,
        requires_confirmation=True,
        preflight=_preflight_delivery,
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
            "Records a payment to a supplier against their bill, after a read-back and confirmation. "
            "Refused if the amount is more than what is owed."
        ),
        args_model=PaySupplierArgs,
        run=_pay_supplier,
        requires_confirmation=True,
        preflight=_preflight_supplier_payment,
    ),
    "add_product": ToolSpec(
        name="add_product",
        description=(
            "Adds a new item to the shop's list with its selling price and opening stock, after a "
            "read-back and confirmation. Use for 'naya maal jodo, biscuit 20 rupaye, 10 packet'."
        ),
        args_model=AddProductArgs,
        run=_add_product,
        requires_confirmation=True,
        preflight=_preflight_new_product,
    ),
    "change_price": ToolSpec(
        name="change_price",
        description=(
            "Changes one product's selling price, after a read-back and confirmation, and keeps the "
            "old price in history. Use for 'cheeni ka rate 45 kar do'."
        ),
        args_model=ChangePriceArgs,
        run=_change_price,
        requires_confirmation=True,
        preflight=_preflight_price_change,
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
