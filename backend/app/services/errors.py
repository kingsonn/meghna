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


class CustomerRequired(MeghnaError):
    """A credit sale without a customer name has nowhere to put the balance."""

    code = "customer_required"


class ToolNotFound(MeghnaError):
    code = "tool_not_found"


class ProviderError(MeghnaError):
    code = "provider_error"
