"""The intent-parser eval set: a fixed set of transcripts with the plan each one must produce.

Mock mode is what runs without keys, so it is what this set measures. It is also the regression
gate for prompt and parser changes: add a transcript here before changing keyword handling.
"""

import json
import re
from pathlib import Path

import pytest

from app.providers.base import ToolDoc
from app.providers.mock import MockReasoningProvider
from app.orchestrator import tools as tools_module

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts.json"
DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def cases():
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


def plan_for(case):
    docs = [ToolDoc(**doc) for doc in tools_module.tool_docs()]
    provider = MockReasoningProvider()
    return provider.plan(
        transcript=case["text"],
        language=case["language"],
        tools=docs,
        shop_context={"mode": case.get("mode", "IDLE")},
        history=[],
    )


@pytest.mark.parametrize("case", cases(), ids=lambda case: f"{case['language']}:{case['text']}")
def test_transcript_plan(case):
    plan = plan_for(case)
    assert plan.tool == case["tool"], f"{case['text']!r} planned {plan.tool!r}, expected {case['tool']!r}"
    for key, expected in case.get("arguments", {}).items():
        assert plan.arguments.get(key) == expected, f"{case['text']!r}: {key} was {plan.arguments.get(key)!r}"
    if case["tool"] is None:
        assert plan.reply, "a plan without a tool must still say something"
        if case["script"] == "devanagari":
            assert DEVANAGARI.search(plan.reply), f"reply should be in Devanagari: {plan.reply!r}"
        else:
            assert not DEVANAGARI.search(plan.reply), f"reply should be Latin script: {plan.reply!r}"


def test_eval_set_covers_every_language_and_form():
    """Guard against a set that quietly shrinks to one easy language."""
    loaded = cases()
    assert {case["language"] for case in loaded} == {"hi", "mr", "en"}
    assert sum(case["tool"] == "start_sale" for case in loaded) >= 9
    assert any(case.get("mode") for case in loaded), "the set must exercise non-IDLE modes too"
    assert any(case["tool"] is None for case in loaded)
