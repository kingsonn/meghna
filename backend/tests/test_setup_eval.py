"""Golden set for the setup conversation. The bar is 90% tool choice and 100% of the guard-rails.

These cases run against the offline provider, which is the fallback used when no live model is
configured; each case is a real utterance shape from a shop floor, not a paraphrase of the prompt.
Live routing is measured separately by `tests/test_routing.py`.
"""

import json
from pathlib import Path

import pytest

from app.providers.base import ToolDoc
from app.providers.mock import MockReasoningProvider

FIXTURES = Path(__file__).parent / "fixtures" / "setup_transcripts.json"
CASES = json.loads(FIXTURES.read_text())
TOOL_BAR = 0.9


def _plan(case: dict):
    provider = MockReasoningProvider()
    context = {
        "setup": {
            "status": case["setup"]["status"],
            "items_count": case["setup"]["items_count"],
            "on_shelf": [],
            "next_step": "",
        }
    }
    return provider.plan(
        transcript=case["text"], language=case["language"], tools=[ToolDoc(**d) for d in []], shop_context=context, history=[]
    )


def test_setup_golden_set_meets_the_bar(capsys):
    rows = []
    tool_hits = 0
    reply_hits = 0
    for case in CASES:
        plan = _plan(case)
        tool_ok = plan.tool == case["tool"]
        reply_ok = case["reply_contains"] is None or (
            plan.reply is not None and case["reply_contains"] in plan.reply
        )
        tool_hits += tool_ok
        reply_hits += reply_ok
        rows.append(
            f"{case['case']:<18} tool={'ok' if tool_ok else 'MISS'} reply={'ok' if reply_ok else 'MISS'} "
            f"got={plan.tool!r} {plan.reply!r}"
        )

    total = len(CASES)
    tool_accuracy = tool_hits / total
    reply_accuracy = reply_hits / total
    print(f"\nsetup eval: {tool_hits}/{total} tool ({tool_accuracy:.0%}), "
          f"{reply_hits}/{total} reply ({reply_accuracy:.0%})")
    for row in rows:
        if "MISS" in row:
            print("  " + row)

    assert tool_accuracy >= TOOL_BAR
    assert reply_accuracy >= TOOL_BAR


def test_eval_set_covers_every_language_and_the_edge_cases():
    languages = {case["language"] for case in CASES}
    assert languages == {"hi", "mr", "en"}
    assert any(case["reply_contains"] for case in CASES), "needs a spoken-question case"
    assert any(case["setup"]["items_count"] == 0 for case in CASES), "needs an empty-shelf case"
    assert any(case["tool"] == "setup_finish" for case in CASES)


@pytest.mark.parametrize("case", CASES, ids=[case["case"] for case in CASES])
def test_each_setup_case(case):
    plan = _plan(case)
    assert plan.tool == case["tool"]
    if case["reply_contains"] is not None:
        assert plan.reply and case["reply_contains"] in plan.reply
