"""First-run setup: from an empty shop to a working shelf, spoken step by step."""

from app.agent.skills import Skill


SKILL = Skill(
    name="setup",
    description="Set up a new shop: name and the first shelf.",
    tools=frozenset({"create_shop", "set_language", "setup_add_stock", "setup_finish", "setup_status"}),
    triggers={
        ("hi"): ("नया धंधा", "नई दुकान", "पहली बार", "दुकान सेट", "सेटअप", "शुरू करो दुकान"),
        ("mr"): ("नवीन दुकान", "पहिल्यांदा", "दुकान सेट", "सेटअप"),
        ("en"): ("new shop", "first time", "set up", "setup"),
    },
    body=(
        "The shop is empty or half-set. Follow the onboarding script: collect the shelf "
        "(spoken lines or one camera photo), read every line back, and finish only on a yes. "
        "setup_status tells you what is still missing. Never skip the read-back: the owner is "
        "listening, not reading."
    ),
    asks={
        "create_shop": {
            ("hi"): "दुकान का नाम क्या है?",
            ("mr"): "दुकानीचे नाव काय आहे?",
            ("en"): "What is the shop's name?",
        },
    },
)
