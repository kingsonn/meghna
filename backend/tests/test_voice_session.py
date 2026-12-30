"""End-to-end checks for the one working voice-session path."""

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import KhataEntry, Product, Sale
from app.orchestrator.tools import CartAddArgs
from tests.conftest import turn


def sale_count() -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count(Sale.id))) or 0)


def product_price(name: str) -> int:
    with SessionLocal() as db:
        return int(db.scalars(select(Product).where(Product.name == name)).one().price_paise)


def test_meta_reports_mock_mode_without_keys(client):
    body = client.get("/api/meta").json()
    assert body["mode"] == "mock"
    assert body["reasoning_provider"] == "mock"
    assert body["shop"]["name"] == "Tara Kirana Store"
    assert body["languages"] == ["hi", "mr", "en"]
    assert body["shop_info"]["product_count"] == 20


def test_client_log_lines_land_in_the_server_log(client, caplog):
    # The phone is where this app breaks and the one place no console can be opened: its `[voice]`
    # lines are posted here and must reach this API's log, whatever the page was doing.
    events = [
        {"event": "door: step", "detail": {"step": "lang1", "language": "hi"}, "at": "2026-12-12T00:00:00Z"},
        {"event": "mic capture: graph suspended, needs a touch", "detail": {"graph": "suspended"}},
    ]
    with caplog.at_level("INFO", logger="app.api.routes"):
        response = client.post("/api/client-log", json={"events": events})

    assert response.status_code == 204
    logged = [record.getMessage() for record in caplog.records if record.name == "app.api.routes"]
    assert any("client door: step" in line and "lang1" in line for line in logged)
    assert any("client mic capture: graph suspended" in line for line in logged)


def test_shop_info_tool_answers_from_the_database(client, session_id):
    before = sale_count()
    response = turn(client, session_id, "dukaan ka naam kya hai", language="hi")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "answer"
    assert body["tool"] in ("get_shop_info", "morning_brief")
    assert "Tara Kirana Store" in body["reply"]
    assert "₹" in body["reply"]
    assert sale_count() == before, "a read-only tool must not write"


def test_sale_is_open_item_then_payment_then_yes(client, session_id):
    price = product_price("Sugar")
    before = sale_count()

    opened = turn(client, session_id, "do kilo cheeni bech di", language="hi").json()
    assert opened["status"] == "answer"
    assert opened["tool"] == "start_sale"
    assert "चीनी" in opened["reply"] or "Sugar" in opened["reply"]
    assert sale_count() == before, "nothing may be written before the worker confirms"

    read_back = turn(client, session_id, "cash", language="hi").json()
    assert read_back["status"] == "needs_confirmation"
    assert read_back["tool"] == "take_payment"
    assert sale_count() == before

    confirmed = turn(client, session_id, "haan", language="hi").json()
    assert confirmed["status"] == "saved"
    assert confirmed["data"]["basket"]["lines"][0]["quantity"] == 2
    assert confirmed["data"]["basket"]["total_paise"] == price * 2
    assert sale_count() == before + 1

    ledger = client.get("/api/ledger").json()
    newest = ledger["recent"][0]
    assert newest["product_name"] == "Sugar"
    assert newest["quantity"] == 2
    assert newest["total_paise"] == price * 2


def test_declining_a_sale_writes_nothing(client, session_id):
    before = sale_count()
    opened = turn(client, session_id, "ek sabun bech di", language="hi").json()
    assert opened["tool"] == "start_sale"
    declined = turn(client, session_id, "nahi", language="hi").json()
    # A "no" is about the bill, not the shop: nothing is written and the bill stays so it can be
    # corrected, instead of the session closing with the read-back still standing.
    assert declined["status"] in ("answer", "cancelled", "closed")
    assert sale_count() == before


def test_sale_reduces_stock(client, session_id):
    with SessionLocal() as db:
        start = db.scalars(select(Product).where(Product.name == "Bath Soap")).one().stock_qty
    turn(client, session_id, "do sabun bech di", language="hi")
    turn(client, session_id, "cash", language="hi")
    turn(client, session_id, "haan", language="hi")
    with SessionLocal() as db:
        now = db.scalars(select(Product).where(Product.name == "Bath Soap")).one().stock_qty
    assert now == start - 2


def test_unknown_product_is_rejected_before_any_write(client, session_id):
    before = sale_count()
    response = turn(client, session_id, "do kilo gold biscuit bech di", language="hi").json()
    assert response["status"] == "error"
    assert response["error_code"] == "product_not_found"
    assert sale_count() == before


def test_total_comes_from_the_database_not_the_model(client, session_id):
    turn(client, session_id, "teen kilo chawal bech di", language="hi")
    turn(client, session_id, "upi", language="hi")
    saved = turn(client, session_id, "haan", language="hi").json()
    line = saved["data"]["basket"]["lines"][0]
    assert line["unit_price_paise"] == product_price("Rice")
    assert saved["data"]["basket"]["payment_mode"] == "upi"


def test_english_and_marathi_turns(client, session_id):
    english = turn(client, session_id, "sold one tea leaves", language="en").json()
    assert english["tool"] == "start_sale"
    assert english["language"] == "en"

    marathi = turn(client, session_id, "दोन साबुन विकले", language="mr").json()
    assert marathi["status"] in ("answer", "needs_confirmation", "saved")
    assert marathi["language"] == "mr"


def test_empty_transcript_is_a_400(client, session_id):
    response = client.post(f"/api/sessions/{session_id}/turn", data={"text": "   ", "language": "hi"})
    assert response.status_code == 400


def test_unknown_session_is_a_404(client):
    response = client.post("/api/sessions/deadbeef/turn", data={"text": "haan", "language": "hi"})
    assert response.status_code == 404


def test_cart_arguments_reject_zero_quantity():
    import pytest

    with pytest.raises(ValueError):
        CartAddArgs(product_name="Sugar", quantity=0)


def test_finished_job_asks_whether_anything_else_is_needed(client, session_id):
    body = turn(client, session_id, "aaj ka hisaab batao", language="hi").json()
    assert body["status"] == "answer"
    assert body["followup"], "the assistant must ask 'anything else?' after a finished job"
    assert body["next"] == "followup"
    assert body["timings"]["total"] >= 0


def test_a_question_at_the_end_of_a_turn_is_never_followed_by_anything_else(client, session_id):
    """One breath, one question. "पैसे कैसे मिले?" followed by "और कुछ चाहिए?" gets its answer
    "नहीं" for the accept/reject reading, and that "नहीं" cancelled the bill she had just started."""
    body = turn(client, session_id, "ek sabun bech do", language="hi").json()
    assert body["reply"].rstrip().endswith("?"), body["reply"]
    assert body["followup"] is None


def test_no_after_a_finished_job_puts_the_assistant_to_sleep(client, session_id):
    turn(client, session_id, "ek sabun bech di", language="hi")
    turn(client, session_id, "cash", language="hi")
    saved = turn(client, session_id, "haan", language="hi").json()
    assert saved["status"] == "saved"
    assert saved["followup"]

    closed = turn(client, session_id, "nahi", language="hi").json()
    assert closed["status"] == "closed"
    assert closed["next"] == "sleep"
    assert closed["followup"] is None
    assert closed["reply"]


def test_a_spoken_yes_with_a_danda_confirms_the_write(client, session_id):
    """Sarvam writes 'हाँ।'; the danda must not stop the yes from confirming the parked sale."""
    before = sale_count()
    turn(client, session_id, "do kilo cheeni bech di", language="hi").json()
    read_back = turn(client, session_id, "cash", language="hi").json()
    assert read_back["status"] == "needs_confirmation"

    confirmed = turn(client, session_id, "हाँ।", language="hi").json()
    assert confirmed["status"] == "saved", confirmed
    assert sale_count() == before + 1


def test_yes_with_nothing_pending_asks_for_the_next_task(client, session_id):
    body = turn(client, session_id, "haan", language="hi").json()
    assert body["status"] == "answer"
    assert body["next"] == "command"
    assert body["tool"] is None


def test_short_wrap_up_phrases_sleep_in_every_language(client, session_id):
    for text, language in (("bas karo", "hi"), ("आता नको", "mr"), ("no thanks", "en")):
        body = turn(client, session_id, text, language=language).json()
        assert body["status"] == "closed", f"{text!r} should end the conversation, got {body['status']}"
        assert body["next"] == "sleep"


def test_every_turn_reports_what_the_agent_did_for_the_thinking_panel(client, session_id):
    """The app shows which model, tool and memory answered; the API has to say so on every turn."""
    body = turn(client, session_id, "do kilo cheeni bech di", language="hi").json()
    trace = body["trace"]
    assert trace["tool"] == "start_sale"
    assert trace["status"] == "answer"
    assert trace["speech"] in ("sarvam", "mock")
    assert trace["memory"] in ("supabase", "redis", "process")
    assert isinstance(trace["history"], int)
    assert trace["model"]
    assert trace["provider"]


def test_a_bill_said_in_one_breath_goes_straight_to_the_read_back(client, session_id):
    """Items and the way they paid in one sentence: only "haan" is left, and nothing is written before it."""
    sugar = product_price("Sugar")
    soap = product_price("Bath Soap")
    before = sale_count()

    read_back = turn(client, session_id, "do kilo cheeni aur ek sabun, cash", language="hi").json()
    assert read_back["status"] == "needs_confirmation", read_back
    assert read_back["tool"] == "take_payment"
    assert sale_count() == before, "a read-back must never write the sale"

    confirmed = turn(client, session_id, "haan", language="hi").json()
    assert confirmed["status"] == "saved", confirmed
    lines = {line["product_name"]: line for line in confirmed["data"]["basket"]["lines"]}
    assert lines["Sugar"]["quantity"] == 2
    assert lines["Bath Soap"]["quantity"] == 1
    assert confirmed["data"]["basket"]["payment_mode"] == "cash"
    assert confirmed["data"]["basket"]["total_paise"] == sugar * 2 + soap
    assert sale_count() == before + 2, "sale_lines keeps one row per line of the bill"


def test_the_first_hello_of_the_day_is_answered_with_the_brief(client, session_id):
    body = turn(client, session_id, "namaste", language="hi").json()
    assert body["tool"] == "morning_brief", body
    assert body["reply"]

    again = turn(client, session_id, "namaste", language="hi").json()
    assert again["tool"] != "morning_brief", again


def test_idle_answers_read_a_new_message_once_and_never_again(client, session_id):
    from app.config import get_settings
    from app.engine import proposals as proposal_store
    from app.services import shops

    with SessionLocal() as db:
        shop = shops.get_by_slug(db, get_settings().demo_shop_slug)
        for index in range(3):
            proposal_store.create(
                db,
                shop_id=shop.id,
                session_id=None,
                tool="place_order",
                arguments={"line": index},
                reply=f"order {index}?",
                source="backoffice",
                action="place_supplier_order",
            )
        db.commit()

    body = turn(client, session_id, "aaj ka hisaab", language="hi").json()
    assert body["status"] == "answer", body
    assert "नया संदेश आया" in body["reply"], body["reply"]
    assert "order 0?" in body["reply"], body["reply"]
    assert len(body["data"]["inbox"]) == 2, body["data"]

    # The next breath must not repeat what was already read out; the other one is new.
    again = turn(client, session_id, "theek hai", language="hi").json()
    assert "order 0?" not in again["reply"], again["reply"]
    assert "order 2?" in again["reply"], again["reply"]

    # Once all three have been read, idle answers stay quiet about them.
    turn(client, session_id, "haan", language="hi")
    quiet = turn(client, session_id, "theek hai", language="hi").json()
    assert "नया संदेश आया" not in quiet["reply"], quiet["reply"]


def test_live_reply_frame_carries_the_language_and_the_camera_request(monkeypatch):
    """WhatsApp-free phone clients act on this frame alone: it has to name the language just spoken
    and any still the turn wants, or the screen keeps its old copy and no photo is ever taken."""
    import asyncio

    from app.config import Settings
    from app.voice.pipeline import MeghnaProcessor

    sent: list[dict] = []
    pushed: list = []

    class Control:
        def __init__(self):
            self.turn = 0

        async def start_turn(self):
            self.turn += 1
            return self.turn

        async def send(self, payload):
            sent.append(payload)

    class Clock:
        started_at = None
        first_audio_ms = None

        def start(self):
            pass

    class Session:
        def __init__(self):
            self.language = "hi"

        def hear(self, text):
            self.language = "en"

    processor = MeghnaProcessor(
        settings=Settings(voice_ack_delay_secs=0),
        session=Session(),
        shop_id=1,
        store=None,
        orchestrator_factory=None,
        clock=Clock(),
        control=Control(),
        tts=None,
    )
    monkeypatch.setattr(processor, "_turn", lambda text: ("Show me the shelf, please.", None, {}, "catalog"))

    async def fake_push(frame, direction=None):
        pushed.append(frame)

    monkeypatch.setattr(processor, "push_frame", fake_push)
    asyncio.run(processor._answer("show me the shelf"))

    reply = next(message for message in sent if message["type"] == "reply")
    assert reply["language"] == "en", "the frame must carry the language the owner just spoke"
    assert reply["camera"] == "catalog", "the phone only takes the still if the frame asks for it"


def test_a_camera_request_is_sent_but_never_spoken(monkeypatch):
    """The ask was synthesized on the socket while the phone fetched the read-back's own audio a
    moment later, so "shelf ya packet ko camera ke samne rakho" played on top of the answer and
    neither line was audible. The request crosses as text only: the tool's read-back is spoken."""
    import asyncio

    from pipecat.frames.frames import OutputAudioRawFrame, TTSSpeakFrame

    from app.config import Settings
    from app.voice.pipeline import MeghnaProcessor

    sent: list[dict] = []
    pushed: list = []
    ask = "shelf ya packet ko camera ke samne rakho"

    class Control:
        def __init__(self):
            self.turn = 0

        async def start_turn(self):
            self.turn += 1
            return self.turn

        async def send(self, payload):
            sent.append(payload)

    class Clock:
        started_at = None
        first_audio_ms = None

        def start(self):
            pass

    class Session:
        def __init__(self):
            self.language = "hi"

        def hear(self, text):
            self.language = "hi"

    def processor_for(reply, camera, *, setup=False, client_speech=False):
        processor = MeghnaProcessor(
            settings=Settings(voice_ack_delay_secs=0),
            session=Session(),
            shop_id=1,
            store=None,
            orchestrator_factory=None,
            clock=Clock(),
            control=Control(),
            tts=None,
        )

        async def fake_push(frame, direction=None):
            pushed.append(frame)

        def turn(text):
            processor._setup_reply = setup
            return reply, None, {}, camera

        processor._client_setup_speech = client_speech
        monkeypatch.setattr(processor, "_turn", turn)
        monkeypatch.setattr(processor, "push_frame", fake_push)
        return processor

    asyncio.run(processor_for(ask, "catalog")._answer("yeh jod do"))

    assert next(message for message in sent if message["type"] == "reply")["camera"] == "catalog"
    assert not [frame for frame in pushed if isinstance(frame, (TTSSpeakFrame, OutputAudioRawFrame))], (
        "a request for a still must not be spoken: its audio ran under the read-back"
    )

    # Mobile setup uses the same WAV player as the photo reply. Older clients need socket audio.
    for enabled in (True, False):
        sent.clear()
        pushed.clear()
        asyncio.run(processor_for("MRP?", None, setup=True, client_speech=enabled)._answer("35"))
        reply = next(message for message in sent if message["type"] == "reply")
        assert reply.get("clientSpeech", False) is enabled
        assert bool(pushed) is not enabled

    pushed.clear()
    # A regular answer still speaks.
    asyncio.run(processor_for("do kilo aata jud gaya", None)._answer("aata jodo"))
    assert [frame for frame in pushed if isinstance(frame, TTSSpeakFrame)], "an answer is still spoken"


def test_a_turn_opens_one_session_and_everything_under_it_reuses_it(client, session_id, monkeypatch):
    """The turn used to check out a fresh pooled connection for the model, the setup gate and the
    memory; each checkout costs a round trip, and over the pooler that was over half a turn."""
    from app.db import current_session, session_scope
    from app.orchestrator.orchestrator import Orchestrator

    seen: dict[str, object] = {}
    real = Orchestrator._handle_turn

    def spy(self, **kwargs):
        seen["bound"] = current_session()
        with session_scope() as inner:
            seen["inner"] = inner
        return real(self, **kwargs)

    monkeypatch.setattr(Orchestrator, "_handle_turn", spy)
    body = turn(client, session_id, "dukan ka naam kya hai", language="hi")
    assert body.status_code == 200, body.text
    assert seen["bound"] is not None, "handle_turn must bind its session for the whole turn"
    assert seen["inner"] is seen["bound"], "a helper under the turn must reuse its connection"


def test_the_socket_reloads_the_session_row_before_answering(client, session_id):
    """The websocket held one state object for the life of the socket while an HTTP turn wrote the
    same row, so it answered from a stale copy — re-asking a question the row had settled and
    calling a finished proposal old work. The row is now re-read at the start of every turn."""
    from app.orchestrator.session_manager import SessionStore

    store = SessionStore()
    with SessionLocal() as db:
        socket_copy = store.get(db, session_id)
        row = store.get(db, session_id)
        row.bill_customer = "Savita Devi"
        row.mode = "KHATA"
        store.save(db, row)

        assert socket_copy.bill_customer is None
        store.refresh(db, socket_copy)
        assert socket_copy.bill_customer == "Savita Devi"
        assert socket_copy.mode == "KHATA"


def test_a_yes_over_a_proposal_already_written_says_it_is_done(client, session_id, monkeypatch):
    """A "yes" heard over work that had just succeeded: when the row is already `confirmed` it is a
    receipt, not a stale question — the old code said "that is old work" about a written sale."""
    from app import messages
    from app.api import routes
    from app.models import Proposal, VoiceSession
    from app.providers.base import Plan

    class Once:
        name = "scripted"

        def plan(self, **_kwargs):
            return Plan(
                tool="add_credit",
                arguments={"customer_name": "Ramesh Yadav", "amount_paise": 10000},
                reading="command",
            )

    monkeypatch.setattr(routes.orchestrator, "reasoning", Once())
    with SessionLocal() as db:
        charges_before = db.scalar(select(func.count()).select_from(KhataEntry))
    parked = turn(client, session_id, "ramesh yadav ke khate mein sau rupaye daal do", language="hi")
    body = parked.json()
    assert body["status"] == "needs_confirmation", body
    with SessionLocal() as db:
        row = db.get(Proposal, db.get(VoiceSession, session_id).proposal_id)
        row.status = "confirmed"  # what the HTTP turn from the other tab did
        db.commit()

    answered = turn(client, session_id, "haan", language="hi").json()
    assert answered["status"] == "answer", answered
    assert answered["reply"] == messages.already_applied("hi"), answered
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(KhataEntry)) == charges_before


def test_a_lone_money_word_with_no_bill_is_not_answered_with_the_days_total(client, session_id, monkeypatch):
    """A stray "नकद।" after the bill closed reached the planner, which picked read_total and read
    out the day's takings as if the owner had asked for them. It is a stray word: answered locally."""
    from app import messages
    from app.api import routes

    class Never:
        name = "never"

        def plan(self, **_kwargs):
            raise AssertionError("a lone money word must not reach the planner")

    monkeypatch.setattr(routes.orchestrator, "reasoning", Never())
    body = turn(client, session_id, "नकद।", language="hi").json()
    assert body["status"] == "answer", body
    assert body["reply"] == messages.no_bill_open("hi"), body


def test_the_shop_info_sentence_skips_a_part_that_is_zero():
    """The owner heard "₹0 उधार" in the middle of the takings — a zero is not worth a word."""
    from app import messages

    info = {
        "name": "Tara Kirana Store",
        "today_sales_count": 2,
        "today_total_paise": 40000,
        "today_cash_paise": 40000,
        "today_upi_paise": 0,
        "today_credit_paise": 0,
        "customer_credit_paise": 0,
        "product_count": 20,
        "low_stock_count": 0,
    }

    hi = messages.shop_info_reply(info=info, language="hi")
    assert "₹0" not in hi, hi
    assert "नकद" in hi and "यूपीआई" not in hi and "उधार में दिया" not in hi, hi
    assert "उधार बाकी कुछ नहीं" in hi, hi

    mr = messages.shop_info_reply(info=info, language="mr")
    assert "₹0" not in mr, mr
    assert "उधारी बाकी काही नाही" in mr, mr

    en = messages.shop_info_reply(info=info, language="en")
    assert "₹0" not in en, en
    assert "No customer credit outstanding" in en, en


def test_the_shop_info_sentence_says_credit_given_and_credit_outstanding_as_two_things():
    """A part-cash bill puts money on the khata; the sentence names that and the balance apart."""
    from app import messages

    info = {
        "name": "Tara Kirana Store",
        "today_sales_count": 3,
        "today_total_paise": 90000,
        "today_cash_paise": 70000,
        "today_upi_paise": 0,
        "today_credit_paise": 20000,
        "customer_credit_paise": 55000,
        "product_count": 20,
        "low_stock_count": 2,
    }

    hi = messages.shop_info_reply(info=info, language="hi")
    assert "₹200 उधार में दिया" in hi, hi
    assert "उधार बाकी ₹550" in hi, hi
    assert "₹0" not in hi, hi
    assert "₹700 नकद और ₹200 उधार में दिया" in hi, hi

    en = messages.shop_info_reply(info=info, language="en")
    assert "₹200 given on credit" in en, en
    assert "Customer credit outstanding ₹550" in en, en
    assert "₹0" not in en, en


def test_a_day_with_no_sales_is_not_read_back_as_zero_sales():
    from app import messages

    info = {
        "name": "Tara Kirana Store",
        "today_sales_count": 0,
        "today_total_paise": 0,
        "today_cash_paise": 0,
        "today_upi_paise": 0,
        "today_credit_paise": 0,
        "customer_credit_paise": 0,
        "product_count": 20,
        "low_stock_count": 0,
    }

    hi = messages.shop_info_reply(info=info, language="hi")
    assert "आज अभी कोई बिक्री नहीं हुई" in hi, hi
    assert "0 बिक्री" not in hi, hi
    assert "कुल ₹0" not in hi, hi


def test_one_lost_pooled_connection_is_retried_once():
    """The pool is recycled, not pre-pinged, so a connection the pooler closed while idle reached the
    first read as an OperationalError and failed the whole turn. A read is retried once, never a write."""
    from sqlalchemy.exc import OperationalError

    from app.db import retry_once

    class Dead:
        def __init__(self):
            self.calls = 0
            self.rollbacks = 0

        def rollback(self):
            self.rollbacks += 1

        def read(self):
            self.calls += 1
            if self.calls == 1:
                raise OperationalError("select 1", {}, Exception("server closed the connection"))
            return "shop"

    dead = Dead()
    assert retry_once(dead, dead.read) == "shop"
    assert (dead.calls, dead.rollbacks) == (2, 1)


def _voice_processor(monkeypatch, spoken: set[str]):
    """A processor wired to a recorder instead of the database, for the frames around a turn."""
    import asyncio
    from types import SimpleNamespace

    from app.config import Settings
    from app.voice.pipeline import MeghnaProcessor

    heard: list[str] = []
    sent: list[dict] = []

    class Control:
        def __init__(self):
            self.turn = 0

        async def start_turn(self):
            self.turn += 1
            return self.turn

        async def send(self, payload):
            sent.append(payload)

    class Clock:
        started_at = None
        first_audio_ms = None

        def start(self):
            pass

    processor = MeghnaProcessor(
        settings=Settings(voice_ack_delay_secs=0),
        session=SimpleNamespace(language="hi", hear=lambda text: None),
        shop_id=1,
        store=None,
        orchestrator_factory=None,
        clock=Clock(),
        control=Control(),
        tts=None,
    )

    async def fake_push(frame, direction=None):
        pass

    async def fake_answer(text):
        heard.append(text)

    monkeypatch.setattr(processor, "push_frame", fake_push)
    monkeypatch.setattr(processor, "_answer", fake_answer)
    processor._spoken = set(spoken)  # noqa: SLF001 - what she last said out loud
    return processor, heard, sent, asyncio


def test_her_own_read_back_never_answers_for_the_owner(monkeypatch):
    """The read-back named the word to say, the phone's speaker played it into its own microphone,
    and Sarvam handed "हो।" back as a turn: MONSTER ULTRA was saved 350 ms after she started asking,
    with no yes from the owner. Her own words are never a turn."""
    from pipecat.frames.frames import BotStoppedSpeakingFrame, BotStartedSpeakingFrame, TranscriptionFrame
    from pipecat.processors.frame_processor import FrameDirection

    processor, heard, sent, asyncio = _voice_processor(
        monkeypatch, {"जोडू", "का", "monster", "ultra", "चार", "can", "हो", "म्हणा"}
    )

    async def run():
        await processor.process_frame(BotStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await processor.process_frame(TranscriptionFrame("हो।", "", ""), FrameDirection.DOWNSTREAM)
        # The speaker's own tail lands after the last word, so the echo window outlives the line.
        await processor.process_frame(BotStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await processor.process_frame(TranscriptionFrame("म्हणा", "", ""), FrameDirection.DOWNSTREAM)

    asyncio.run(run())

    assert heard == [], "an echo of her read-back must never confirm the entry"
    assert not [message for message in sent if message["type"] == "transcript"], (
        "the phone must not be told that a line was heard when it was her own voice"
    )


def test_an_owner_talking_over_her_waits_for_her_to_stop(monkeypatch):
    """Two voices played at once: the read-back was still going out when the next turn's answer
    started. A line that is not hers is held instead of answered on top of the reply."""
    from pipecat.frames.frames import BotStoppedSpeakingFrame, BotStartedSpeakingFrame, TranscriptionFrame
    from pipecat.processors.frame_processor import FrameDirection
    from app.voice.pipeline import ECHO_TAIL_SECONDS

    processor, heard, _, asyncio = _voice_processor(monkeypatch, {"जोडू", "का"})

    async def run():
        await processor.process_frame(BotStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await processor.process_frame(
            TranscriptionFrame("do kilo cheeni bech do", "", ""), FrameDirection.DOWNSTREAM
        )
        assert heard == [], "a turn must not land on top of the reply she has not finished"
        await processor.process_frame(BotStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await asyncio.sleep(ECHO_TAIL_SECONDS + 0.2)

    asyncio.run(run())
    assert heard == ["do kilo cheeni bech do"], "the held line is taken once she is quiet"


def test_a_line_the_room_carried_after_she_stopped_is_a_turn_at_once(monkeypatch):
    from pipecat.frames.frames import BotStoppedSpeakingFrame, BotStartedSpeakingFrame, TranscriptionFrame
    from pipecat.processors.frame_processor import FrameDirection
    from app.voice.pipeline import ECHO_TAIL_SECONDS

    processor, heard, sent, asyncio = _voice_processor(monkeypatch, {"जोडू", "का"})

    async def run():
        await processor.process_frame(BotStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await processor.process_frame(BotStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await asyncio.sleep(ECHO_TAIL_SECONDS + 0.05)
        await processor.process_frame(TranscriptionFrame("aaj ka hisaab", "", ""), FrameDirection.DOWNSTREAM)

    asyncio.run(run())

    assert heard == ["aaj ka hisaab"], "the echo guard must not go deaf after one read-back"
    assert [message for message in sent if message["type"] == "transcript"]


def test_price_arriving_during_echo_tail_is_processed_once(monkeypatch):
    from pipecat.frames.frames import BotStoppedSpeakingFrame, TranscriptionFrame
    from pipecat.processors.frame_processor import FrameDirection
    from app.voice.pipeline import ECHO_TAIL_SECONDS

    processor, heard, _, asyncio = _voice_processor(monkeypatch, {"tea", "price"})

    async def run():
        await processor.process_frame(BotStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await processor.process_frame(TranscriptionFrame("35", "", ""), FrameDirection.DOWNSTREAM)
        await asyncio.sleep(ECHO_TAIL_SECONDS + 0.05)
        assert heard == ["35"]
        await processor.process_frame(BotStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        await asyncio.sleep(ECHO_TAIL_SECONDS + 0.05)

    asyncio.run(run())
    assert heard == ["35"]


def test_tara_wake_and_spoken_identity(client, session_id):
    from app import messages, spoken
    from app.orchestrator.orchestrator import strip_wake_word
    from app.providers.prompt import static_block

    for language, name in (("en", "Tara"), ("hi", "तारा"), ("mr", "तारा")):
        assert "You are Tara" in static_block(language)
        assert name in messages.going_quiet(language)
        assert name in messages.setup_intro(owner_name="", language=language)
        assert name in messages.small_talk("greeting", language)
        assert spoken.detect_small_talk("hello " + name) == "greeting"
    for wake in ("Tara", "TAARA", "हे तारा", "Hey Tara", "तारा"):
        assert strip_wake_word(f"{wake}, दो किलो चीनी") == "दो किलो चीनी"
    for text in ("Tarak", "Sitara", "ताराबाई", "तारा के लिए तीन नोटबुक", "sell milk to Tara"):
        assert strip_wake_word(text) == text
    response = turn(client, session_id, "तारा।", language="hi").json()
    assert response["reply"] == messages.listening_again("hi")
