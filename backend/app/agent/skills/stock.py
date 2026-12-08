"""Stock: deliveries in, corrections, shelf counts and expiry."""

from app.agent.skills import Skill


SKILL = Skill(
    name="stock",
    description="Record deliveries, fix counts, check what is left and what expires.",
    tools=frozenset({"receive_delivery", "adjust_stock", "check_stock", "expiry_check", "go_stock"}),
    triggers={
        ("hi"): (
            "आया है",
            "माल आ",
            "डिलीवरी",
            "कितना स्टॉक",
            "कितना बचा",
            "स्टॉक है",
            "एक्सपायरी",
            "खराब",
        ),
        ("mr"): (
            "माल आला",
            "डिलिव्हरी",
            "किती स्टॉक",
            "किती उरलं",
            "एक्स्पायरी",
        ),
        ("en"): ("delivery", "came in", "stock left", "how many", "expiry", "expired"),
    },
    body=(
        "receive_delivery adds to the shelf; adjust_stock sets a counted number (mode=set) — pick "
        "the one the words mean. Stock is never negative. When the owner says a supplier brought "
        "goods and also that money is owed, this skill and the supplier skill load together: "
        "record the delivery first, then the dues."
    ),
    asks={
        "receive_delivery": {
            ("hi"): "कौन सा माल आया, कितना आया?",
            ("mr"): "कोणता माल आला, किती आला?",
            ("en"): "What arrived, and how much?",
        },
    },
)
