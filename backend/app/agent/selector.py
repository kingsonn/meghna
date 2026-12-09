"""The selector: which skills does this turn need?

Deterministic first — trigger words, the skill that ran last (stickiness), and bare continuations
("haan", "aur") that inherit the previous turn's skills. Only when that yields nothing or too many
candidates does the caller spend a small model call to break the tie. Returns one to three skills,
so "udhaar likho aur aata mangwao" loads khata and order together instead of refusing one half.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.agent.skills import ALL, Skill

# Bare words that continue whatever was happening: they select nothing by themselves but inherit
# the last turn's selection when it exists.
CONTINUATIONS = ("haan", "हाँ", "हां", "ho gaya", "ok", "ठीक", "बाकी", "aur", "और", "जी")


@dataclass
class Selection:
    skills: tuple[Skill, ...]
    how: str  # "triggers" | "sticky" | "continuation" | "model" | "fallback"


def _score(skill: Skill, text: str) -> int:
    text = text.lower()
    hits = 0
    for lang_triggers in skill.triggers.values():
        for trigger in lang_triggers:
            if trigger.lower() in text:
                hits += 1
    return hits


def _fold(value: str) -> str:
    return " ".join((value or "").lower().split())


def _mentions_product(text: str, product_names: tuple[str, ...]) -> bool:
    """A catalogue name in the sentence is evidence of a sale, in every language the shelf carries."""
    haystack = f" {_fold(text)} "
    for name in product_names:
        shown = _fold(name)
        if shown and f" {shown} " in haystack:
            return True
    return False


def select(
    transcript: str,
    last_skills: tuple[str, ...] = (),
    model_break_tie=None,
    product_names: tuple[str, ...] = (),
) -> Selection:
    """Pick 1-3 skills for this turn.

    model_break_tie: an optional async callable (transcript, candidates) -> list[str] used only
    when deterministic selection is ambiguous. It may return skill names; unknown names are
    dropped, and an empty result falls back to `general`.
    """
    text = (transcript or "").strip()
    lowered = text.lower()

    if not lowered:
        return Selection((ALL[-1],), "fallback")  # general

    # A bare continuation inherits the last turn's skills.
    if lowered in CONTINUATIONS or len(lowered) <= 4 and lowered in CONTINUATIONS:
        if last_skills:
            chosen = tuple(ALL_BY_NAME[n] for n in last_skills if n in ALL_BY_NAME)
            if chosen:
                return Selection(chosen, "continuation")

    scored = sorted(((s, _score(s, text)) for s in ALL), key=lambda pair: -pair[1])
    best = [pair for pair in scored if pair[1] > 0]

    # "do kilo maggi Fatima ke khate mein" names no verb the trigger list knows, but every word of
    # the job is there. The catalogue is the language-independent evidence: a product on the shelf
    # in the sentence means the sale skill rides along with whatever else matched.
    if product_names and _mentions_product(text, product_names) and all(s.name != "sale" for s, _ in best):
        best.insert(0, (ALL_BY_NAME["sale"], 1))

    if len(best) == 1:
        return Selection((best[0][0],), "triggers")

    if len(best) in {2, 3} and best[0][1] >= best[1][1]:
        # Multiple distinct hits: take them together (that is the point), capped at three.
        return Selection(tuple(s for s, _ in best[:3]), "triggers")

    if model_break_tie is not None:
        names = model_break_tie(text, [s.name for s in ALL])
        chosen = tuple(ALL_BY_NAME[n] for n in names if n in ALL_BY_NAME)[:3]
        if chosen:
            return Selection(chosen, "model")

    if last_skills:
        chosen = tuple(ALL_BY_NAME[n] for n in last_skills if n in ALL_BY_NAME)
        if chosen:
            return Selection(chosen, "sticky")

    return Selection((ALL[-1],), "fallback")  # general


ALL_BY_NAME = {s.name: s for s in ALL}
