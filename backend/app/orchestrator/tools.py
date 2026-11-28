"""Typed tool registry. A model can only name a tool that lives here, with arguments validated here."""

import logging
from dataclasses import dataclass
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import formatting, messages
from app.models import Shop
from app.schemas import Language
from app.services import customers, inventory, purchases, sales, shops
from app.services.errors import CreditOverpaid, CustomerRequired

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
    if args.amount_paise > customer.credit_paise:
        raise CreditOverpaid(
            f"{customer.name} owes {customer.credit_paise} paise; a payment of {args.amount_paise} is too much",
            customer=customer.name,
            outstanding_paise=customer.credit_paise,
        )
    return messages.read_back_credit_payment(
        customer=customer.name,
        amount_paise=args.amount_paise,
        remaining_paise=customer.credit_paise - args.amount_paise,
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
        return ToolResult(
            reply=messages.outstanding_reply(
                customer=customer.name, amount_paise=customer.credit_paise, language=ctx.language
            ),
            data={
                "outstanding": {
                    "customer_name": customer.name,
                    "amount_paise": customer.credit_paise,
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
    "ToolContext",
    "ToolResult",
    "ToolSpec",
    "UpdateStockArgs",
    "resolve",
    "tool_docs",
]
