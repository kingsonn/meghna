"""Khata: who owes what — add a customer, lend on credit, take payments, read balances."""

from app.agent.skills import Skill


SKILL = Skill(
    name="khata",
    description="Customer credit: add names, write udhaar, record payments, read balances.",
    tools=frozenset({"open_khata", "add_customer", "add_credit", "record_payment", "read_balance"}),
    triggers={
        ("hi"): (
            "उधार",
            "खाता",
            "कितना बाकी",
            "बाकी है",
            "पैसे दे गए",
            "जमा",
            "नाम लिखो",
            "ग्राहक जोड़ो",
        ),
        ("mr"): (
            "उधार",
            "खाते",
            "किती बाकी",
            "जमा",
            "नाव लिहा",
            "ग्राहक जोडा",
        ),
        ("en"): (
            "khata",
            "khaata",
            "udhaar",
            "udhar",
            "udhari",
            "credit",
            "owes",
            "balance",
            "baaki hai",
            "baki hai",
            "paid back",
            "add customer",
        ),
    },
    body=(
        "A balance is what the khata says it is — never trust a mirrored number. A payment larger "
        "add_credit is an old hand-out with no goods sold this turn; goods leaving the shelf now "
        "are a SALE on credit (start_sale / take_payment, payment_mode credit or extra_credit). "
        "A payment is capped at what is owed and the read-back says what is left. When a sale sentence also "
        "charges the khata ('do kilo cheeni aur Ramesh ke udhaar mein likh do'), this skill and the "
        "sale skill load together and both steps queue."
    ),
    asks={
        "record_payment": {
            ("hi"): "कितने रुपये आए, और किसके खाते से?",
            ("mr"): "किती रुपये आले, आणि कोणत्या खात्यावरून?",
            ("en"): "How much came in, and from whose khata?",
        },
    },
)
