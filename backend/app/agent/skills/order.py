"""Supplier orders: what to buy, how much, and sending it off."""

from app.agent.skills import Skill


SKILL = Skill(
    name="order",
    description="Draft and send purchase orders and customer orders; suggest a reorder.",
    tools=frozenset({
        "order_from_supplier", "draft_order", "edit_order", "send_order", "reorder_suggest",
        "place_order", "list_orders", "deliver_order",
    }),
    triggers={
        ("hi"): (
            "मंगवाओ",
            "मंगवा",
            "ऑर्डर",
            "माल मंगा",
            "फिर से मंगाओ",
            "रिऑर्डर",
        ),
        ("mr"): (
            "मागवा",
            "मागव",
            "ऑर्डर",
            "पुन्हा मागवा",
            "रीऑर्डर",
        ),
        ("en"): ("order", "reorder", "buy more", "send order", "mangwao", "mangwa", "mangao"),
    },
    body=(
        "The order is a durable draft like the sale cart: edit one line ('aata 20 kilo kar do') "
        "without repeating the rest. Three things must be in the draft before it leaves: the "
        "supplier, the items, and how much of each. The rate is optional — without it the read-back "
        "says the rate comes with the bill. Only send_order writes, and it sends over WhatsApp. "
        "A supplier order asks the supplier for goods; a customer's order (place_order) is goods "
        "the shop keeps for them, leaving the shelf only when it is delivered (deliver_order)."
    ),
    asks={
        "draft_order": {
            ("hi"): "क्या मंगाना है और कितना?",
            ("mr"): "काय मागवायचं आणि किती?",
            ("en"): "What should be ordered, and how much?",
        },
        "send_order": {
            ("hi"): "किस सप्लायर को भेजना है?",
            ("mr"): "कोणत्या पुरवठादाराला पाठवायचे?",
            ("en"): "Which supplier should it go to?",
        },
    },
)
