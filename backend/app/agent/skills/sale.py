"""Sale: the cart. Items in, total read aloud, payment taken, written only on a yes."""

from app.agent.skills import Skill


SKILL = Skill(
    name="sale",
    description="Run a sale: add items, read the total back, take payment, confirm.",
    tools=frozenset(
        {"start_sale", "add_item", "remove_item", "read_total", "take_payment", "cancel_sale", "check_cash"}
    ),
    triggers={
        ("hi"): (
            "बिकवाओ",
            "लिख दो",
            "बिल",
            "किलो",
            "पैकेट",
            "लीटर",
            "ग्राहक ने लिया",
            "कितना हुआ",
            "पैसे मिल",
            "नकद",
            "उधार दे",
        ),
        ("mr"): (
            "विक",
            "बिल",
            "किलो",
            "पॅकेट",
            "लिटर",
            "किती झालं",
            "पैसे मिळाले",
            "रोख",
            "उधारीला",
        ),
        ("en"): (
            "sold",
            "sell",
            "bech",
            "becha",
            "bech di",
            "bill",
            "total",
            "payment",
            "cash",
            "credit",
            "cart",
        ),
    },
    body=(
        "The cart is a durable draft: it survives a dropped call and another worker. Several "
        "products in one breath are one add_item per product — queue them in steps, then read the "
        "total. Payment lands only after the read-back is confirmed with 'haan'. If the customer "
        "took goods on credit, this skill and the khata skill load together."
    ),
    asks={
        "take_payment": {
            ("hi"): "नकद मिला या उधार लिखूं?",
            ("mr"): "रोख मिळाले की उधारी लिहू?",
            ("en"): "Was it cash, or on khata?",
        },
    },
)
