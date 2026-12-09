"""Inbox: the back office's suggestions, one at a time, approved by voice."""

from app.agent.skills import Skill


SKILL = Skill(
    name="inbox",
    description="Walk the back office's pending suggestions and approve or reject each.",
    tools=frozenset({"open_inbox", "next_item", "approve", "reject"}),
    triggers={
        ("hi"): ("सुझाव", "इनबॉक्स", "कुछ काम", "देखो क्या बाकी"),
        ("mr"): ("सूचना", "इनबॉक्स", "काय बाकी"),
        ("en"): ("suggestion", "inbox", "anything pending", "recommendations"),
    },
    body=(
        "One suggestion at a time, spoken plainly, then wait: 'haan' approves exactly the item just "
        "read. Never approve in a batch. The inbox also carries proposals the owner rejected at the "
        "door — rejecting again is allowed and silent."
    ),
)
