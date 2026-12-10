"""Memory: what the shop was told to remember, and finding it again by meaning or by words.

This is knowledge, not a ledger. Nothing in the memory skill can move stock, take money, change a
price or send an order, and the body says so: a sentence that carries goods, rupees or a quantity
belongs to sale, khata, stock or a supplier, even when it also says "yaad rakhna". The separation is
kept by the tool descriptions and the examples here, never by a phrase list — the same rule has to
hold in a language this file has never seen.
"""

from app.agent.skills import Skill


SKILL = Skill(
    name="memory",
    description="Remember what the owner tells the shop, and find it again later.",
    tools=frozenset({"remember_note", "recall_notes", "forget_note"}),
    triggers={
        ("hi"): (
            "याद रख",
            "याद है",
            "याद है क्या",
            "भूल जा",
            "भूल जाओ",
            "याद दिला",
        ),
        ("mr"): (
            "आठवणीत",
            "आठवतं",
            "आठवत आहे",
            "विसर",
            "विसरून",
            "आठवण",
        ),
        ("en"): (
            "remember",
            "note that",
            "keep in mind",
            "do you recall",
            "forget",
            "yaad",
            "bhool",
        ),
    },
    body=(
        "A fact is kept whole and found later by meaning, so it can be said in one language and "
        "asked for in another. Two rules decide the tool. A sentence that names goods, rupees, a "
        "quantity, a price or a supplier is a sale, a khata entry, a stock move or an order, and its "
        "own tool writes it — 'yaad rakho' does not turn it into a note. And memory never answers "
        "what the books answer: sales, who owes what, stock and prices come from their read tools. "
        "Recalling is read-only; forgetting retires one note and nothing else. A supplier's message is "
        "not a note: it waits in the inbox, answered with approve."
    ),
)
