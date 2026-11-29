"""Layer 2, part one: the mode state machine.

The model is never told "you can do anything". Each turn offers it only the tools of the mode the
shop is in, so a sale cannot quietly become a purchase order because the words were ambiguous.

Modes are cheap to enter and leave, and they are stored on the session row, not in the model's
head: a turn that resumes on another worker sees the same mode.

    IDLE -> SALE / KHATA / STOCK / CATALOG / SUPPLIERS -> (confirm) -> IDLE
    SETUP (empty shop) -> CATALOG -> SUPPLIERS -> STOCK -> IDLE
    INBOX (owner answering a back-office recommendation) -> IDLE

A pending proposal parks the session in the mode of that proposal until the owner says yes or no,
so "haan" can never be applied to a different job than the one that was read back.
"""

from enum import StrEnum

from app.schemas import Language


class Mode(StrEnum):
    IDLE = "IDLE"
    SETUP = "SETUP"
    SALE = "SALE"
    KHATA = "KHATA"
    STOCK = "STOCK"
    CATALOG = "CATALOG"
    SUPPLIERS = "SUPPLIERS"
    SUPPLIER_ORDER = "SUPPLIER_ORDER"
    INBOX = "INBOX"


# Always offered, in every mode: the shop's own identity and the setup status the onboarding script
# reads. Everything else is earned by being in the right mode.
GLOBAL_TOOLS: frozenset[str] = frozenset({"get_shop_info", "setup_status"})

MODE_TOOLS: dict[Mode, frozenset[str]] = {
    Mode.IDLE: frozenset(),
    Mode.SETUP: frozenset({"setup_add_stock", "setup_finish"}),
    Mode.SALE: frozenset(
        {"record_sale", "record_basket_sale", "check_stock", "lookup_price", "customer_outstanding"}
    ),
    Mode.KHATA: frozenset({"record_credit_payment", "customer_outstanding", "check_stock"}),
    Mode.STOCK: frozenset({"update_stock", "check_stock", "reorder_suggest", "expiry_check", "lookup_price"}),
    Mode.CATALOG: frozenset({"add_product", "change_price", "lookup_price", "expiry_check", "check_stock"}),
    Mode.SUPPLIERS: frozenset(
        {"place_order", "list_orders", "deliver_order", "supplier_dues", "pay_supplier", "record_purchase"}
    ),
    Mode.SUPPLIER_ORDER: frozenset(
        {"place_order", "list_orders", "deliver_order", "supplier_dues", "pay_supplier", "record_purchase"}
    ),
    Mode.INBOX: frozenset({"check_stock", "customer_outstanding", "list_orders"}),
}

# Which mode a tool *belongs* to. A tool absent from here is a read that any mode may offer.
TOOL_MODE: dict[str, Mode] = {
    "record_sale": Mode.SALE,
    "record_basket_sale": Mode.SALE,
    "record_credit_payment": Mode.KHATA,
    "update_stock": Mode.STOCK,
    "add_product": Mode.CATALOG,
    "change_price": Mode.CATALOG,
    "place_order": Mode.SUPPLIERS,
    "record_purchase": Mode.SUPPLIERS,
    "deliver_order": Mode.SUPPLIERS,
    "pay_supplier": Mode.SUPPLIERS,
    "setup_add_stock": Mode.SETUP,
    "setup_finish": Mode.SETUP,
}

# The onboarding chain from an empty shop to a working one.
SETUP_CHAIN: tuple[Mode, ...] = (Mode.SETUP, Mode.CATALOG, Mode.SUPPLIERS, Mode.STOCK, Mode.IDLE)

LABELS: dict[Mode, dict[Language, str]] = {
    Mode.SETUP: {"hi": "दुकान सेट हो रही है", "en": "setting up the shop"},
    Mode.SALE: {"hi": "बिक्री", "en": "a sale"},
    Mode.KHATA: {"hi": "उधार", "en": "khata"},
    Mode.STOCK: {"hi": "स्टॉक", "en": "stock"},
    Mode.CATALOG: {"hi": "सामान", "en": "the catalogue"},
    Mode.SUPPLIERS: {"hi": "सप्लायर", "en": "suppliers"},
    Mode.SUPPLIER_ORDER: {"hi": "सप्लायर का ऑर्डर", "en": "a supplier order"},
    Mode.INBOX: {"hi": "सुझाव", "en": "a recommendation"},
    Mode.IDLE: {"hi": "दुकान", "en": "the shop"},
}


def label(mode: Mode, language: Language) -> str:
    return LABELS.get(mode, LABELS[Mode.IDLE]).get(language, LABELS[Mode.IDLE]["en"])


def parse(value: str | None) -> Mode:
    try:
        return Mode(value or Mode.IDLE)
    except ValueError:
        return Mode.IDLE


def mode_for_tool(tool: str) -> Mode | None:
    return TOOL_MODE.get(tool)


def permitted(mode: Mode, tool: str) -> bool:
    """IDLE is the neutral shop: it offers every read and every entry point, because an owner can
    start anything from it. A working mode is narrow: only its own tools plus the global ones."""
    if tool in GLOBAL_TOOLS:
        return True
    if mode is Mode.IDLE:
        return True
    return tool in MODE_TOOLS.get(mode, frozenset())


def tools_for(mode: Mode, all_tools: list[str]) -> list[str]:
    return [name for name in all_tools if permitted(mode, name)]


def after_tool(mode: Mode, tool: str) -> Mode:
    """Where the session stands once `tool` has run (read-only tools leave the mode alone)."""
    target = TOOL_MODE.get(tool)
    if target is None:
        return mode
    return target


def after_confirmation(mode: Mode, tool: str) -> Mode:
    """A confirmed write closes the job it belonged to. The supplier relationship is carried in the
    conversation and the orders table, not by pinning the session into a mode: leaving the mode on
    would block the owner's next, unrelated request."""
    if tool in {"setup_add_stock", "setup_finish"}:
        return Mode.CATALOG
    return Mode.IDLE
