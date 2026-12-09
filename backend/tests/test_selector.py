"""Selector behaviour: two-intent sentences load two skills; continuations inherit; no mutex."""

from app.agent.selector import select
from app.agent.skills import ALL_BY_NAME


def test_one_clear_trigger_selects_one_skill():
    picked = select("कितना उधार बाकी है सविता का")
    assert picked.skills[0].name == "khata"
    assert picked.how == "triggers"


def test_two_intents_in_one_breath_load_two_skills():
    picked = select("रमेश के उधार में लिख दो और आटा मंगवा दो")
    names = {s.name for s in picked.skills}
    assert "khata" in names and "order" in names, names
    assert len(picked.skills) <= 3


def test_bare_haan_continues_the_previous_skills():
    picked = select("haan", last_skills=("sale",))
    assert picked.how == "continuation"
    assert picked.skills[0].name == "sale"


def test_unrecognised_text_falls_back_to_general():
    picked = select("आज मौसम कैसा है")
    assert picked.how in {"model", "sticky", "fallback"}
    assert picked.skills[-1].name == "general"


def test_model_tiebreak_is_used_only_when_deterministic_finds_nothing():
    calls = []

    def fake_model(text, candidates):
        calls.append(text)
        return ["stock"]

    picked = select("कल का हिसाब देखो", model_break_tie=fake_model)
    assert picked.how == "model" and picked.skills[0].name == "stock"
    assert len(calls) == 1


def test_model_returning_unknown_names_falls_back():
    picked = select("कुछ समझ नहीं आया", model_break_tie=lambda t, c: ["nonexistent"])
    assert picked.skills[-1].name == "general"


def test_english_and_marathi_triggers_work():
    assert select("how much stock is left").skills[0].name == "stock"
    assert select("उधारीला लिहू").skills[0].name in {"sale", "khata"}


def test_every_skill_name_resolvable():
    for name in ALL_BY_NAME:
        assert ALL_BY_NAME[name].tools


def test_a_catalogue_name_carries_the_sale_skill():
    """The words name goods; the catalogue is the language-independent evidence that a sale is being asked for."""
    picked = select("दो किलो चीनी फातिमा के खाते में", product_names=("चीनी", "साखर", "Sugar"))

    assert "sale" in {skill.name for skill in picked.skills}
