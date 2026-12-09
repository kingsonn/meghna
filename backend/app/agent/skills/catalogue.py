"""Catalogue: add, correct, reprice or retire the items the shop sells — by voice or by photo."""

from app.agent.skills import Skill


SKILL = Skill(
    name="catalogue",
    description="Add or edit items and prices; read a shelf photo.",
    tools=frozenset(
        {
            "add_product",
            "update_product",
            "set_price",
            "add_alias",
            "disable_product",
            "scan_catalog",
            "ask_price",
            "go_catalog",
        }
    ),
    triggers={
        ("hi"): (
            "नया माल",
            "माल जोड़ो",
            "डालो",
            "दाम",
            "रेट",
            "कीमत",
            "बदल दो",
            "फोटो",
            "तस्वीर",
            "कितने का",
        ),
        ("mr"): (
            "नवीन वस्तू",
            "वस्तू जोडा",
            "माल जोडा",
            "भाव",
            "दर",
            "बदल",
            "फोटो",
            "कितीला",
        ),
        ("en"): (
            "new item",
            "add product",
            "price",
            "rate",
            "change price",
            "photo",
            "picture",
            "how much is",
        ),
    },
    body=(
        "Prices always come from the database — never invent one. After a photo read, read every "
        "parsed line back and write only on a yes: the batch parks on the draft so the owner can "
        "correct one line ('सर्फ़ का दाम 95 कर दो') without repeating the photo. Adding a product "
        "that already exists tops up its stock instead of failing."
    ),
    asks={
        "add_product": {
            ("hi"): "कितने का बेचोगे, और कितना माल आया है?",
            ("mr"): "कितीला विकाल, आणि किती माल आलं आहे?",
            ("en"): "What price will you sell it at, and how much arrived?",
        },
        "set_price": {
            ("hi"): "किस चीज़ का दाम बदलना है, और नया दाम क्या है?",
            ("mr"): "कोणत्या वस्तूचा भाव बदलायचा आहे, आणि नवीन भाव काय?",
            ("en"): "Which item's price, and what is the new price?",
        },
    },
)
