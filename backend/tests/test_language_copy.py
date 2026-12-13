"""The shop's own language in every spoken line, and that language's own voice behind it.

A shop that signed up in English still heard Hindi in places: one line was written only in Hindi
and Romanised Hindi, the hot-line table fell back to Hindi, a mode was named in English, and the
live Sarvam socket kept the speaker it was built with while only the language tag moved. These
checks fail when any of those come back.
"""

import ast
import asyncio
import inspect
import pathlib
import re
from types import SimpleNamespace

import pytest

from app import messages
from app.config import get_settings
from app.engine import modes
from app.providers.prompt import build_system_prompt
from app.schemas import ShopContext
from app.services import reply_templates
from app.voice.pipeline import MeghnaProcessor
from tests.conftest import turn

DEVANAGARI = re.compile(r"[\u0900-\u097F]")
PUNCTUATION = re.compile(r"[।.\s]*")
MESSAGES_PATH = pathlib.Path(messages.__file__)
LANGUAGES = ("hi", "mr", "en")


def _builders():
    """Every public copy builder that takes a language, and nothing else private."""
    for name, fn in vars(messages).items():
        if name.startswith("_"):
            continue
        if not inspect.isfunction(fn) or fn.__module__ != messages.__name__:
            continue
        if "language" in inspect.signature(fn).parameters:
            yield name, fn


def _probe_args(fn) -> dict | None:
    """Plain ASCII stand-ins for the values a builder drops into its sentence, or None if it needs
    a shape this probe cannot guess (a list of records, a nested total). A product name in
    Devanagari would make an English sentence look like Hindi and hide a real leak."""
    args = {}
    for param in inspect.signature(fn).parameters.values():
        if param.name == "language" or param.default is not inspect.Parameter.empty:
            continue
        if param.annotation is int or param.name.endswith("_paise"):
            args[param.name] = 2
        elif param.annotation is list:
            args[param.name] = ["Item A"]
        elif param.annotation is bool:
            args[param.name] = True
        elif param.annotation is dict:
            args[param.name] = {}
        else:
            args[param.name] = "Item A"
    try:
        fn(language="hi", **args)
    except Exception:  # noqa: BLE001 - a shape the probe cannot fill is covered by its own test
        return None
    return args


def _copy_triples() -> list[tuple[int, tuple]]:
    """Every `_t(language, hi, en, mr)` call in the copy store, as line number and its three lines."""
    tree = ast.parse(MESSAGES_PATH.read_text())
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != "_t":
            continue
        found.append((node.lineno, tuple(node.args[1:4])))
    return found


def test_no_copy_builder_answers_an_english_shop_in_hindi():
    leaks = []
    compared = 0
    for name, fn in _builders():
        args = _probe_args(fn)
        if args is None:
            continue
        compared += 1
        said = fn(language="en", **args)
        if DEVANAGARI.search(said):
            leaks.append(f"{name}: {said[:70]}")
    assert compared > 100, f"the probe only reached {compared} builders"
    assert not leaks, "Hindi copy for an English shop:\n" + "\n".join(leaks)


def test_no_copy_builder_answers_a_marathi_shop_in_hindi():
    same = []
    for name, fn in _builders():
        args = _probe_args(fn)
        if args is None:
            continue
        if fn(language="hi", **args) == fn(language="mr", **args):
            same.append(name)
    assert not same, "Marathi lines that are the Hindi line:\n" + "\n".join(same)


def test_the_copy_store_keeps_three_distinct_lines():
    """A line added in Hindi with the English or Marathi slot filled by copying it would slip past
    the probe above: this reads the table itself."""
    thin, copied = [], []
    triples = _copy_triples()
    assert len(triples) > 80, f"only {len(triples)} triples found"
    for line, copies in triples:
        if len(copies) != 3:
            thin.append(f"line {line}: {len(copies)} copies")
            continue
        if all(
            isinstance(copy, ast.Constant)
            and isinstance(copy.value, str)
            and PUNCTUATION.fullmatch(copy.value)
            for copy in copies
        ):
            # Devanagari Hindi and Marathi share the danda, so a joiner reads the same in both.
            continue
        rendered = [ast.dump(copy) for copy in copies]
        if len(set(rendered)) != 3:
            copied.append(f"line {line}: {ast.unparse(copies[0])[:60]}")
    assert not thin, "a sentence without all three languages:\n" + "\n".join(thin)
    assert not copied, "the same sentence in two languages:\n" + "\n".join(copied)


def test_every_hot_line_is_recorded_in_all_three_languages():
    missing = {
        key: sorted(set(LANGUAGES) - set(lines))
        for key, lines in reply_templates.HOT_LINES.items()
        if set(LANGUAGES) - set(lines)
    }
    assert not missing, f"hot lines without a language: {missing}"


def test_a_hot_line_missing_in_a_language_is_never_read_out_in_hindi(monkeypatch):
    monkeypatch.setitem(reply_templates.HOT_LINES, "probe_line", {"hi": "ठीक है।"})
    assert reply_templates.spoken_for("probe_line", "hi") == "ठीक है।"
    assert reply_templates.spoken_for("probe_line", "mr") is None
    assert reply_templates.spoken_for("probe_line", "en") is None


def test_every_mode_is_named_in_every_language():
    thin = {
        mode.value: sorted(set(LANGUAGES) - set(labels)) for mode, labels in modes.LABELS.items()
    }
    assert not {mode: gone for mode, gone in thin.items() if gone}
    assert modes.label(modes.Mode.SALE, "mr") == "विक्री"
    assert modes.label(modes.Mode.SALE, "en") == "a sale"


def test_the_socket_speaks_a_reply_with_the_voice_of_its_language():
    class FakeTTS:
        def __init__(self):
            self._settings = SimpleNamespace(language="hi-IN", voice="kavya_hi_conversational")
            self.updates = []

        @staticmethod
        def Settings(**kwargs):
            return kwargs

        async def _update_settings(self, settings):
            self.updates.append(settings)
            self._settings = SimpleNamespace(**settings)

    processor = object.__new__(MeghnaProcessor)
    processor._tts = FakeTTS()  # noqa: SLF001 - the processor's own handle
    processor._settings = get_settings()  # noqa: SLF001

    asyncio.run(processor._speak_in("en"))  # noqa: SLF001
    assert processor._tts.updates[-1] == {"language": "en-IN", "voice": "simran_enhi_customer"}

    asyncio.run(processor._speak_in("mr"))  # noqa: SLF001
    assert processor._tts.updates[-1] == {"language": "mr-IN", "voice": "ishita_mr_conversational"}

    sent = len(processor._tts.updates)
    asyncio.run(processor._speak_in("mr"))  # noqa: SLF001
    assert len(processor._tts.updates) == sent, "the socket was reconfigured with nothing to change"


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_language_has_its_own_voice(language):
    settings = get_settings()
    assert settings.tts_speaker(language), f"{language} has no speaker"
    others = {settings.tts_speaker(other) for other in LANGUAGES} - {settings.tts_speaker(language)}
    assert settings.tts_speaker(language) not in others


def test_the_secondary_language_reaches_the_model_without_changing_the_reply_language():
    """The shop is asked for two languages at sign-up. The second one is there to be understood, not
    to switch the reply: it travels in the shop context, and the guide still asks for the first."""
    shop = ShopContext(
        id=1,
        slug="probe",
        name="Probe Store",
        owner_name="Probe",
        address="",
        currency="INR",
        preferred_language="en",
        secondary_language="mr",
    )
    context = shop.model_dump()
    prompt = build_system_prompt(language="en", tools=[], shop_context=context)
    assert '"secondary_language":"mr"' in prompt
    assert "Write the reply in plain Indian English" in prompt


def _claim_the_demo_shop(language: str) -> None:
    """Give the demo shelf an owner, the way sign-up does, with the language they chose at the door."""
    from sqlalchemy import select, text

    from app.db import SessionLocal
    from app.models import Shop

    with SessionLocal() as db:
        shop = db.execute(
            select(Shop).where(Shop.slug == get_settings().demo_shop_slug)
        ).scalar_one()
        db.execute(
            text(
                "insert into owners (shop_id, phone, name) "
                "values (:shop, '9000000042', 'Probe Owner')"
            ),
            {"shop": shop.id},
        )
        shop.preferred_language = language
        db.commit()


def test_an_owned_shop_answers_in_its_primary_language_whatever_the_microphone_heard(client):
    """The owner chose English at the door. A Hindi question — or a Hindi session row left behind by
    an earlier build — must not pull the answer back into Hindi, which is what happened live."""
    _claim_the_demo_shop("en")
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    body = turn(client, session, "कितना स्टॉक है", language="hi").json()
    assert body["language"] == "en"
    assert not DEVANAGARI.search(body["reply"]), body["reply"]


def test_a_shop_nobody_has_claimed_keeps_the_language_the_screen_asks_for(client):
    """The demo shelf has no owner to have chosen, so the screen still decides — curl and the eval
    scripts lean on this, and so do the tests that drive one shop in three languages."""
    session = client.post("/api/sessions", params={"language": "mr"}).json()["session_id"]
    body = turn(client, session, "कितना स्टॉक है", language="mr").json()
    assert body["language"] == "mr"



def test_a_read_back_never_names_the_word_the_owner_has_to_say():
    """The read-back said "'हो' म्हणा", the phone's speaker played that into its own microphone, and
    the echo confirmed the entry before the owner answered. A read-back asks the question and leaves
    the answer to the owner: no spoken line tells them which word to say back."""
    asks = {
        "hi": ("कहिए",),
        "mr": ("म्हणा",),
        "en": ("Say yes", "say yes"),
    }
    for language in LANGUAGES:
        lines = [
            messages.read_back_sale(
                product="Sugar", quantity=2, unit="kilo", total_paise=9000, mode="cash",
                language=language,
            ),
            messages.read_back_setup_stock(
                items=[{"name": "Monster Ultra", "quantity": 4, "unit": "can", "price_paise": 25000}],
                language=language,
            ),
            messages.confirmation_not_understood(language),
        ]
        for line in lines:
            for word in asks[language]:
                assert word not in line, f"{language}: {line}"


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_line_after_a_finished_job_asks_nothing(language):
    """The old line was "और कुछ चाहिए?" — a yes/no question, answered "नहीं", and a "नहीं" is also
    how the owner rejects a read-back. The closing line invites the next sentence, not a verdict."""
    line = messages.next_up(language)
    assert line
    assert "?" not in line and "？" not in line, line
