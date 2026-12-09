"""Supplier orders: what to buy, how much, and sending it off."""

from app.agent.skills import Skill


SKILL = Skill(
    name="order",
    description="Draft and send purchase orders; suggest a reorder from sales.",
    tools=frozenset({"order_from_supplier", "draft_order", "edit_order", "send_order", "reorder_suggest"}),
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
        "without repeating the rest. Only send_order writes — after a full read-back and a yes. "
        "reorder_suggest is read-only and proposes quantities from the last week's sales; the "
        "owner decides."
    ),
    asks={
        "draft_order": {
            ("hi"): "क्या मंगाना है और कितना?",
            ("mr"): "काय मागवायचं आणि किती?",
            ("en"): "What should be ordered, and how much?",
        },
    },
)
