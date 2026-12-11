"""Suppliers: who sells to the shop, what the shop owes them, and payments out."""

from app.agent.skills import Skill


SKILL = Skill(
    name="supplier",
    description="Suppliers: numbers, orders, deliveries, dues and payments.",
    tools=frozenset(
        {
            "add_supplier",
            "update_supplier",
            "link_product_supplier",
            "supplier_dues",
            "pay_supplier",
            "set_delivery_price",
            "list_suppliers",
            "scan_supplier",
            "go_suppliers",
        }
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
        "is a write: read it back and wait for the yes. A supplier is only reachable when the 10 "
        "digit number is on file: that number is how orders leave on WhatsApp and how the supplier's "
        "reply finds this shop. A delivery is reconciled against the waiting bill, corrections are "
        "spoken line by line, and a new item's selling price is the owner's call before stock moves."
    ),
    asks={
        "pay_supplier": {
            ("hi"): "कितने रुपये भेजने हैं, और किस सप्लायर को?",
            ("mr"): "किती रुपये पाठवायचे, आणि कोणत्या पुरवठादाराला?",
            ("en"): "How much to pay, and to which supplier?",
        },
        "add_supplier": {
            ("hi"): "सप्लायर का नाम और 10 अंकों का नंबर बताइए।",
            ("mr"): "पुरवठादाराचे नाव आणि 10 अंकी नंबर सांगा.",
            ("en"): "The supplier's name and their 10-digit number.",
        },
    },
)
