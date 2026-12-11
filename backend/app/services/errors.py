"""Domain exceptions. Services raise these; the API and orchestrator turn them into spoken errors."""


class MeghnaError(Exception):
    """Base class for expected, user-facing failures."""

    code = "meghna_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ShopNotFound(MeghnaError):
    code = "shop_not_found"


class ShopClosed(MeghnaError):
    """The counter is shut; nothing may be sold until the owner opens it."""

    code = "shop_closed"


class CatalogueLocked(MeghnaError):
    """The catalogue and the shelf stay as they are while the counter is open.

    A running counter changes prices and counts under the owner's feet: the line read out for one
    customer is not the line the next one is charged. So the shelf is edited before opening or after
    closing, never mid-sale.
    """

    code = "catalogue_locked"


class ProductNotFound(MeghnaError):
    code = "product_not_found"

    def __init__(self, message: str, *, query: str | None = None) -> None:
        super().__init__(message)
        # The words the owner used, so the spoken error never repeats an English internal message.
        self.query = query


class AmbiguousProduct(ProductNotFound):
    """Two or more products fit what was said; the assistant asks which one instead of guessing."""

    code = "ambiguous_product"

    def __init__(self, query: str, names: list[str]) -> None:
        super().__init__(f"'{query}' matches more than one product: {', '.join(names)}")
        self.query = query
        self.names = names


class InsufficientStock(MeghnaError):
    code = "insufficient_stock"

    def __init__(self, message: str, *, item: str = "", have: int = 0, want: int = 0, unit: str = "") -> None:
        super().__init__(message)
        # What the owner needs to hear, in numbers, not in an English sentence.
        self.item, self.have, self.want, self.unit = item, have, want, unit


class NamedError(MeghnaError):
    """An error about one named thing, carrying the owner's words and any already-speakable copy."""

    def __init__(self, message: str, *, name: str | None = None, spoken: str | None = None) -> None:
        super().__init__(message)
        self.name = name
        self.spoken = spoken


class InvalidQuantity(MeghnaError):
    code = "invalid_quantity"


class CustomerNotFound(NamedError):
    code = "customer_not_found"


class CreditOverpaid(MeghnaError):
    """A payment larger than what the customer owes. Never applied; the balance is unchanged."""

    code = "over_credit"

    def __init__(self, message: str, *, customer: str = "", outstanding_paise: int = 0) -> None:
        super().__init__(message)
        self.customer = customer
        self.outstanding_paise = outstanding_paise


class CashShort(MeghnaError):
    """The cash counted is less than the bill. Nothing is written; the shopkeeper is told the gap."""

    code = "cash_short"

    def __init__(self, *, total_paise: int, received_paise: int) -> None:
        super().__init__("The cash received is less than the bill")
        self.total_paise = total_paise
        self.received_paise = received_paise


class CustomerRequired(MeghnaError):
    """A credit sale without a customer name has nowhere to put the balance."""

    code = "customer_required"


class ToolNotFound(MeghnaError):
    code = "tool_not_found"


class ProviderError(MeghnaError):
    code = "provider_error"


class DuplicateProduct(MeghnaError):
    code = "duplicate_product"


class SupplierNotFound(NamedError):
    code = "supplier_not_found"


class SupplierOverpaid(MeghnaError):
    """A supplier payment larger than the bill. Never applied; the payable is unchanged."""

    code = "supplier_overpaid"

    def __init__(self, message: str, *, supplier: str = "", due_paise: int = 0) -> None:
        super().__init__(message)
        self.supplier = supplier
        self.due_paise = due_paise


class OrderNotFound(NamedError):
    code = "order_not_found"


class ProductInactive(MeghnaError):
    code = "product_inactive"


class RoutingUnavailable(MeghnaError):
    """Every candidate model is out of budget or cooling down after failures."""

    code = "routing_unavailable"


class NoteNotFound(NamedError):
    """A memory note that is not on the shop's list (already forgotten, or never there)."""

    code = "note_not_found"
