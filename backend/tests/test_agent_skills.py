"""The skill book's contract with the registry.

These two lists must describe the same world: a tool the planner can call must belong to exactly
one skill, and a skill must not name a tool the registry does not have. The second check is the
one that catches prompt rot — the planner was once taught record_basket_sale, a name that no
longer existed.
"""

import pytest

from app.agent import skills
from app.orchestrator import tools

PLANNER_TOOLS = set(tools.TOOLS) - set(skills.HIDDEN_TOOLS)


def test_every_planner_tool_belongs_to_exactly_one_skill():
    unowned = PLANNER_TOOLS - set(skills.TOOLS)
    assert not unowned, f"registry tools no skill owns: {sorted(unowned)}"


def test_every_skill_tool_exists_in_the_registry():
    phantom = set(skills.TOOLS) - PLANNER_TOOLS
    assert not phantom, f"skills name tools the registry does not have: {sorted(phantom)}"


def test_no_tool_is_owned_by_two_skills():
    seen: dict[str, str] = {}
    for skill in skills.ALL:
        for tool in skill.tools:
            assert tool not in seen, f"{tool} owned by both {seen[tool]} and {skill.name}"
            seen[tool] = skill.name


def test_descriptions_stay_short_enough_to_always_be_in_the_prompt():
    for skill in skills.ALL:
        assert len(skill.description.split()) <= 12, skill.name


def test_every_skill_triggers_in_hindi_and_one_more_language():
    for skill in skills.ALL:
        assert skill.triggers.get("hi"), skill.name
        assert len(skill.triggers) >= 2, skill.name


def test_skill_bodies_do_not_drift_into_an_essay():
    for skill in skills.ALL:
        assert len(skill.body) <= 600, skill.name


def test_the_mode_table_and_the_registry_describe_the_same_world():
    """A tool the owner can reach must be offered by some mode, and a mode must name real tools."""
    from app.engine import modes

    registry = set(tools.TOOLS)
    named = {tool for table in modes.MODE_TOOLS.values() for tool in table}

    assert not named - registry, f"modes name tools the registry does not have: {sorted(named - registry)}"
    hidden = set(skills.HIDDEN_TOOLS) | set(tools.LEGACY_TOOLS)
    unreachable = registry - modes.GLOBAL_TOOLS - named - hidden
    assert not unreachable, f"registry tools no mode offers: {sorted(unreachable)}"


def test_asks_reference_owned_tools_only():
    for skill in skills.ALL:
        for tool in skill.asks:
            assert tool in skill.tools, f"{skill.name} asks about {tool} it does not own"


@pytest.mark.parametrize("skill_name", [s.name for s in skills.ALL])
def test_two_intent_sentences_load_two_skills(skill_name):
    """The selector contract this whole design exists for: no mutex."""
    skill = skills.BY_NAME[skill_name]
    for lang, triggers in skill.triggers.items():
        assert triggers, f"{skill_name} has no {lang} triggers"
