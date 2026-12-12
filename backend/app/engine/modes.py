"""Layer 2, part one: the mode state machine.

The model is never told "you can do anything". Each turn offers it only the tools of the mode the
shop is in, so a sale cannot quietly become a purchase order because the words were ambiguous.

Modes are cheap to enter and leave, and they are stored on the session row, not in the model's
head: a turn that resumes on another worker sees the same mode.

    IDLE -> SALE / KHATA / STOCK / CATALOG / SUPPLIERS / SUPPLIER_ORDER / INBOX -> (confirm) -> IDLE
    SETUP (empty shop) -> CATALOG -> SUPPLIERS -> STOCK -> IDLE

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


# Always offered, in every mode: the owner can confirm or drop what was read back, step out of a
# mode, ask what the shop can do, and check the shop's identity or setup status.
GLOBAL_TOOLS: frozenset[str] = frozenset(
    {
        "confirm",
        "reject",
        "back_to_idle",
        "help",
        "get_shop_info",
        "setup_status",
        # Memory is knowledge, not a mode: a fact can be kept or looked up whatever the shop is
        # doing, and none of the three touches stock, money, a price or an order.
        "remember_note",
        "recall_notes",
        "forget_note",
    }
)

# The spec's tool table, one row per mode. IDLE holds only the entry points and quick reads: it is
# where the owner starts anything, and never where a write happens.
MODE_TOOLS: dict[Mode, frozenset[str]] = {
    Mode.IDLE: frozenset(
        {
            "open_shop",
            "close_shop",
            "start_sale",
            "open_khata",
            "check_stock",
            "ask_price",
            "morning_brief",
            "low_stock",
            "sales_by_item",
            "list_suppliers",
            "open_inbox",
            "order_from_supplier",
            "go_catalog",
            "go_suppliers",
            "go_stock",
            "check_cash",
        }
    ),
    # Setup keeps two extras beyond the spec's create_shop/set_language: the first-run onboarding
    # script asks for the shelf and reads it back (setup_add_stock / setup_finish).
    # scan_catalog is read-only: a shelf photo fills the setup queue, never the catalogue directly.
    Mode.SETUP: frozenset({"create_shop", "set_language", "setup_add_stock", "setup_finish", "scan_catalog"}),
    Mode.CATALOG: frozenset(
        {"add_product", "update_product", "set_price", "add_alias", "disable_product", "scan_catalog"}
    ),
    Mode.SUPPLIERS: frozenset(
        {
            "add_supplier",
            "update_supplier",
            "link_product_supplier",
            "supplier_dues",
            "pay_supplier",
            "set_delivery_price",
            "list_suppliers",
            "scan_supplier",
        }
    ),
    Mode.STOCK: frozenset({"receive_delivery", "adjust_stock", "check_stock", "low_stock", "expiry_check"}),
    Mode.SALE: frozenset(
        {
            "add_item",
            "remove_item",
            "set_quantity",
            "read_total",
            "take_payment",
            "cancel_sale",
            "check_cash",
            "sales_by_item",
        }
    ),
    Mode.KHATA: frozenset({"add_customer", "add_credit", "record_payment", "read_balance"}),
    Mode.SUPPLIER_ORDER: frozenset(
        {"draft_order", "edit_order", "send_order", "reorder_suggest", "place_order", "list_orders", "deliver_order"}
    ),
    Mode.INBOX: frozenset({"next_item", "approve", "reject_inbox_item"}),
}

# Which mode a write tool *belongs* to. Entry tools map to the mode they enter.
TOOL_MODE: dict[str, Mode] = {
    "create_shop": Mode.SETUP,
    "set_language": Mode.SETUP,
    "setup_add_stock": Mode.SETUP,
    "setup_finish": Mode.SETUP,
    "add_product": Mode.CATALOG,
    "update_product": Mode.CATALOG,
    "set_price": Mode.CATALOG,
    "add_alias": Mode.CATALOG,
    "disable_product": Mode.CATALOG,
    "add_supplier": Mode.SUPPLIERS,
    "update_supplier": Mode.SUPPLIERS,
    "link_product_supplier": Mode.SUPPLIERS,
    "pay_supplier": Mode.SUPPLIERS,
    "set_delivery_price": Mode.SUPPLIERS,
    "receive_delivery": Mode.STOCK,
    "adjust_stock": Mode.STOCK,
    "add_customer": Mode.KHATA,
    "add_credit": Mode.KHATA,
    "record_payment": Mode.KHATA,
    "take_payment": Mode.SALE,
    "send_order": Mode.SUPPLIER_ORDER,
    "place_order": Mode.SUPPLIER_ORDER,
    "deliver_order": Mode.SUPPLIER_ORDER,
    "approve": Mode.INBOX,
    "reject_inbox_item": Mode.INBOX,
    "start_sale": Mode.SALE,
    "scan_catalog": Mode.CATALOG,
    "check_cash": Mode.SALE,
    "scan_supplier": Mode.SUPPLIERS,
    "open_khata": Mode.KHATA,
    "open_inbox": Mode.INBOX,
    "order_from_supplier": Mode.SUPPLIER_ORDER,
    "go_catalog": Mode.CATALOG,
    "go_suppliers": Mode.SUPPLIERS,
    "go_stock": Mode.STOCK,
}

# The onboarding chain from an empty shop to a working one.
SETUP_CHAIN: tuple[Mode, ...] = (Mode.SETUP, Mode.IDLE)

# Tools that enter a mode without writing anything.
MODE_ENTRY_TOOLS: frozenset[str] = frozenset(
    {
        "start_sale",
        "open_khata",
        "open_inbox",
        "order_from_supplier",
        "go_catalog",
        "go_suppliers",
        "go_stock",
    }
)

LABELS: dict[Mode, dict[Language, str]] = {
    Mode.SETUP: {"hi": "दुकान सेट हो रही है", "mr": "दुकान तयार होत आहे", "en": "setting up the shop"},
    Mode.SALE: {"hi": "बिक्री", "mr": "विक्री", "en": "a sale"},
    Mode.KHATA: {"hi": "उधार", "mr": "उधारी", "en": "khata"},
    Mode.STOCK: {"hi": "स्टॉक", "mr": "साठा", "en": "stock"},
    Mode.CATALOG: {"hi": "सामान", "mr": "माल", "en": "the catalogue"},
    Mode.SUPPLIERS: {"hi": "सप्लायर", "mr": "पुरवठादार", "en": "suppliers"},
    Mode.SUPPLIER_ORDER: {"hi": "सप्लायर का ऑर्डर", "mr": "पुरवठादाराची ऑर्डर", "en": "a supplier order"},
    Mode.INBOX: {"hi": "सुझाव", "mr": "सूचना", "en": "a recommendation"},
    Mode.IDLE: {"hi": "दुकान", "mr": "दुकान", "en": "the shop"},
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
    """Global tools are always offered. Everything else must belong to the current mode: a mode is
    the permission, and stepping out of it is itself a tool (back_to_idle)."""
    if tool in GLOBAL_TOOLS:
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
    """A confirmed write closes the job it belonged to, so the owner's next request starts clean."""
    if tool == "setup_add_stock":
        return Mode.SETUP
    return Mode.IDLE
