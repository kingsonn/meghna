"""Skill book: what the agent can do, grouped by job.

Each skill owns a disjoint set of registered tools, a one-line description that is always in the
planner's prompt, trigger phrases for the deterministic selector, and a short body loaded only
when the skill is selected (progressive disclosure — the planner never sees all bodies at once).

The mode state machine in app/engine/modes.py stays as the permission gate; the skill book
replaces it as the *context* selector, so one breath can load two skills ("udhaar likho aur aata
mangwao") instead of refusing one half of the sentence.
"""

from dataclasses import dataclass, field

Language = str  # "hi" | "mr" | "en" — a Literal, kept as a plain string here


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    tools: frozenset[str]
    triggers: dict[Language, tuple[str, ...]]
    body: str
    asks: dict[str, dict[Language, str]] = field(default_factory=dict)


from app.agent.skills.catalogue import SKILL as CATALOGUE
from app.agent.skills.general import SKILL as GENERAL
from app.agent.skills.inbox import SKILL as INBOX
from app.agent.skills.khata import SKILL as KHATA
from app.agent.skills.memory import SKILL as MEMORY
from app.agent.skills.order import SKILL as ORDER
from app.agent.skills.sale import SKILL as SALE
from app.agent.skills.setup import SKILL as SETUP
from app.agent.skills.stock import SKILL as STOCK
from app.agent.skills.supplier import SKILL as SUPPLIER

ALL: tuple[Skill, ...] = (
    SETUP,
    CATALOGUE,
    STOCK,
    SALE,
    KHATA,
    SUPPLIER,
    ORDER,
    MEMORY,
    INBOX,
    GENERAL,
)

BY_NAME: dict[str, Skill] = {skill.name: skill for skill in ALL}
ALL_BY_NAME = BY_NAME  # alias used by the selector

# Tools the planner must never see (invoice route internals), removed before skill coverage checks.
HIDDEN_TOOLS: frozenset[str] = frozenset({"record_purchase", "add_catalog_batch"})

TOOLS: dict[str, Skill] = {}
for _skill in ALL:
    for _tool in _skill.tools:
        if _tool in TOOLS:
            raise RuntimeError(f"{_tool} is owned by both {_skill.name} and {TOOLS[_tool].name}")
        TOOLS[_tool] = _skill
