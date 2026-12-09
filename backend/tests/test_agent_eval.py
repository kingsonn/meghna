"""The golden gate: real shop utterances load the right skills and offer the right tools.

Offline and deterministic — no model call — so it can run on every change and catch the regression
that hurts most in the field: a correct sentence that loads the wrong skill book, or a mode that
hides the one tool the words are asking for.
"""

import json
from pathlib import Path

import pytest

from app.agent import selector
from app.engine import modes

CASES = json.loads((Path(__file__).parent / "agent_cases.json").read_text(encoding="utf-8"))

# The golden set: 90 utterances, 30 in each language, 30 of them asking for two jobs in one breath.
# The five continuation cases ride along outside the rate so "haan" keeps being pinned.
GATE = [case for case in CASES if case.get("kind") != "continuation"]
CONTINUATIONS = [case for case in CASES if case.get("kind") == "continuation"]

SKILL_GATE = 0.97
TOOL_GATE = 0.95
MULTI_GATE = 0.90


def _outcome(case: dict) -> tuple[list[str], list[str]]:
    selection = selector.select(case["utterance"], tuple(case.get("last_skills", ())))
    chosen = sorted(skill.name for skill in selection.skills)
    offered: list[str] = []
    if "mode" in case:
        mode = modes.parse(case["mode"])
        offered = modes.tools_for(mode, [tool for skill in selection.skills for tool in skill.tools])
    return chosen, offered


def test_the_golden_set_is_the_size_the_gate_counts():
    assert len(GATE) == 90
    assert sum(1 for case in GATE if case.get("multi")) == 30
    assert sum(1 for case in GATE if any("\u0900" <= ch <= "\u097f" for ch in case["utterance"])) >= 50


def test_golden_gate():
    """One number per promise, so a regression names which promise broke, not just "a test"."""
    skill_misses: list[str] = []
    tool_misses: list[str] = []
    multi_misses: list[str] = []
    violations: list[str] = []
    tool_scored = 0
    for case in GATE:
        chosen, offered = _outcome(case)
        wanted = sorted(case["skills"])
        skills_ok = chosen == wanted
        if not skills_ok:
            skill_misses.append(f"{case['utterance']}: wanted {wanted}, got {chosen}")
        if case.get("must_offer"):
            tool_scored += 1
            if any(tool not in offered for tool in case["must_offer"]):
                tool_misses.append(f"{case['utterance']}: offered {offered}, wanted {case['must_offer']}")
        for tool in case.get("must_not_offer", []):
            if tool in offered:
                violations.append(f"{case['utterance']}: {tool} offered in {case['mode']}")
        if case.get("multi"):
            tools_ok = all(tool in offered for tool in case.get("must_offer", []))
            if not (skills_ok and tools_ok):
                multi_misses.append(case["utterance"])

    skill_rate = (len(GATE) - len(skill_misses)) / len(GATE)
    tool_rate = (tool_scored - len(tool_misses)) / tool_scored
    multi_cases = [case for case in GATE if case.get("multi")]
    multi_rate = (len(multi_cases) - len(multi_misses)) / len(multi_cases)

    assert not violations, f"a money write is offered where it must not be: {violations}"
    assert skill_rate >= SKILL_GATE, f"skills {skill_rate:.1%} < {SKILL_GATE:.0%}: {skill_misses}"
    assert tool_rate >= TOOL_GATE, f"tools {tool_rate:.1%} < {TOOL_GATE:.0%}: {tool_misses}"
    assert multi_rate >= MULTI_GATE, f"multi-intent {multi_rate:.1%} < {MULTI_GATE:.0%}: {multi_misses}"


@pytest.mark.parametrize("case", CONTINUATIONS, ids=[case["utterance"] for case in CONTINUATIONS])
def test_a_continuation_stays_in_the_skill_it_answers(case):
    chosen, _ = _outcome(case)
    assert chosen == sorted(case["skills"])


@pytest.mark.parametrize("case", CASES, ids=[case["utterance"] for case in CASES])
def test_golden_case_loads_the_skills_and_offers_the_tools(case):
    selection = selector.select(case["utterance"], tuple(case.get("last_skills", ())))
    chosen = sorted(skill.name for skill in selection.skills)
    assert chosen == sorted(case["skills"]), f"selected {chosen} via {selection.how}"

    if "mode" not in case:
        return
    mode = modes.parse(case["mode"])
    offered = modes.tools_for(mode, [tool for skill in selection.skills for tool in skill.tools])
    for tool in case.get("must_offer", []):
        assert tool in offered, f"{tool} not offered in {mode.value}"
    for tool in case.get("must_not_offer", []):
        assert tool not in offered, f"{tool} must not be offered in {mode.value}"
