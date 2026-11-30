"""Domain exceptions. Services raise these; the API and orchestrator turn them into spoken errors."""


class MeghnaError(Exception):
    """Base class for expected, user-facing failures."""

    code = "meghna_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ShopNotFound(MeghnaError):
    code = "shop_not_found"


class ProductNotFound(MeghnaError):
    code = "product_not_found"


class AmbiguousProduct(ProductNotFound):
    """Two or more products fit what was said; the assistant asks which one instead of guessing."""

    code = "ambiguous_product"

    def __init__(self, query: str, names: list[str]) -> None:
        super().__init__(f"'{query}' matches more than one product: {', '.join(names)}")
        self.query = query
        self.names = names


class InsufficientStock(MeghnaError):
    code = "insufficient_stock"


class InvalidQuantity(MeghnaError):
    code = "invalid_quantity"


class CustomerNotFound(MeghnaError):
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


class SupplierNotFound(MeghnaError):
    code = "supplier_not_found"


class SupplierOverpaid(MeghnaError):
    """A supplier payment larger than the bill. Never applied; the payable is unchanged."""

    code = "supplier_overpaid"

    def __init__(self, message: str, *, supplier: str = "", due_paise: int = 0) -> None:
        super().__init__(message)
        self.supplier = supplier
        self.due_paise = due_paise


class OrderNotFound(MeghnaError):
    code = "order_not_found"


class ProductInactive(MeghnaError):
    code = "product_inactive"


class RoutingUnavailable(MeghnaError):
    """Every candidate model is out of budget or cooling down after failures."""

    code = "routing_unavailable"
