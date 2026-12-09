"""The prompt's two blocks: a cacheable static prefix, and per-skill examples that stay valid."""

import re

import pytest

from app.orchestrator.tools import TOOLS
from app.providers.base import ToolDoc
from app.providers.prompt import SKILL_EXAMPLES, build_system_prompt, static_block

LANGUAGES = ("hi", "mr", "en")


def _tools() -> list[ToolDoc]:
    return [
        ToolDoc(name=name, description=spec.description, arguments_schema={})
        for name, spec in list(TOOLS.items())[:3]
    ]


def test_every_example_argument_validates_against_its_tool():
    """An example the model copies must be a call the tool accepts, or it teaches a bad call."""
    from pydantic import ValidationError

    import json

    for language in LANGUAGES:
        for skill, by_language in SKILL_EXAMPLES.items():
            for _, answer in by_language[language]:
                plan = json.loads(answer.format())
                spec = TOOLS[plan["tool"]]
                try:
                    spec.args_model.model_validate(plan["arguments"])
                except ValidationError as exc:  # pragma: no cover - the message names the example
                    raise AssertionError(f"{skill}/{language}: {answer} -> {exc}") from exc


def test_every_skill_has_two_examples_in_every_language():
    from app.agent.skills import ALL

    assert {skill.name for skill in ALL} == set(SKILL_EXAMPLES)
    for skill, by_language in SKILL_EXAMPLES.items():
        for language in LANGUAGES:
            assert len(by_language[language]) == 2, f"{skill}/{language}"


def test_the_static_block_is_first_and_byte_identical():
    first = build_system_prompt(language="hi", tools=_tools(), shop_context={"shop": "A"}, active_skills=["sale"])
    second = build_system_prompt(
        language="hi",
        tools=_tools()[1:],
        shop_context={"shop": "B", "setup": {"status": "collecting"}},
        active_skills=["khata", "stock"],
    )

    assert first.startswith(static_block("hi")) and second.startswith(static_block("hi"))
    assert static_block("hi") == static_block("hi")
    prefix = len(static_block("hi"))
    assert first[:prefix] == second[:prefix]


def test_the_examples_are_the_active_skills_ones():
    prompt = build_system_prompt(language="hi", tools=_tools(), shop_context={}, active_skills=["khata"])

    assert "सविता का 500 रुपये उधार लिखो" in prompt
    assert "साबुन का दाम क्या है" not in prompt, "an inactive skill's example is noise"


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_plan_the_model_copies_survives_the_parser(language):
    """The examples end up in a raw JSON completion, not a schema-guided one: they must parse."""
    import json

    from app.providers.base import parse_plan_json
    from app.providers.prompt import examples_for

    _, answer = examples_for(language, ["sale"])[0]
    parsed = parse_plan_json(answer)
    assert parsed.tool == "start_sale", re.sub(r"\s+", " ", answer)


def test_the_setup_prompt_keeps_an_unpriced_line_in_the_queue():
    """The queue asks for a missing price; a prompt that refuses the call loses the item instead."""
    from app.providers.prompt import SETUP_TEMPLATE

    assert "price_paise 0" in SETUP_TEMPLATE
    assert "do not call the tool" not in SETUP_TEMPLATE.lower()


def test_a_plan_wrapped_under_a_mistyped_key_keeps_its_tool():
    """Azure's gpt-oss once answered {"final{": {...}} with reply/reading beside it: the tool was lost."""
    from app.providers.base import parse_plan_json

    raw = (
        '{"final{": {"tool": "start_sale", "arguments": {"items": [{"product_name": "चीनी", '
        '"quantity": 2}], "payment_mode": "cash", "customer_name": "सविता"}}, '
        '"reply": null, "reading": "command", "confidence": 0.99, "alternatives": []}'
    )

    plan = parse_plan_json(raw)

    assert plan.tool == "start_sale"
    assert plan.arguments["customer_name"] == "सविता"
    assert plan.confidence == 0.99
