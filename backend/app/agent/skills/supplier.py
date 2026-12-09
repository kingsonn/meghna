"""Suppliers: who sells to the shop, what the shop owes them, and payments out."""

from app.agent.skills import Skill


SKILL = Skill(
    name="supplier",
    description="Suppliers: link goods, check dues, pay them.",
    tools=frozenset(
        {"add_supplier", "update_supplier", "link_product_supplier", "supplier_dues", "pay_supplier", "go_suppliers"}
    ),
    triggers={
        ("hi"): (
            "सप्लायर",
            "आपूर्ति",
            "दुकान का बकाया",
            "भुगतान करो",
            "कंपनी जोड़ो",
        ),
        ("mr"): (
            "पुरवठादार",
            "दुकानीचे बाकी",
            "पैसे भरा",
            "कंपनी जोडा",
        ),
        ("en"): ("supplier", "vendor", "dues", "pay the", "company"),
    },
    body=(
        "Dues are purchases minus payments, read from the ledger — never estimated. A payment out "
        "is a write: read it back and wait for the yes. Linking a product to a supplier is what "
        "makes reorder prices honest later, so ask for it when a new supplier is added without one."
    ),
    asks={
        "pay_supplier": {
            ("hi"): "कितने रुपये भेजने हैं, और किस सप्लायर को?",
            ("mr"): "किती रुपये पाठवायचे, आणि कोणत्या पुरवठादाराला?",
            ("en"): "How much to pay, and to which supplier?",
        },
    },
)
