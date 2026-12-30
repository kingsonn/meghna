"""The Pipecat pipeline: microphone in, Sarvam STT, the orchestrator, Sarvam TTS, speaker out.

The orchestrator is unchanged — a websocket turn and an HTTP turn run the same `handle_turn`, so
a tool call behaves identically whichever door it came through. What this module adds is the parts
the browser cannot do: streaming transcription, interruption, and a reply that starts playing in
one audio chunk instead of waiting for a synthesized file.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from collections.abc import AsyncGenerator

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    OutputAudioRawFrame,
    TTSSpeakFrame,
    TranscriptionFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

from app import messages
from app.config import Settings
from app.db import SessionLocal, retry_once, turn_scope
from app.models import Shop
from app.services import reply_templates
from app.services.reply_templates import LANGUAGE_CODES
from app.voice.serializer import SAMPLE_RATE, ControlChannel, RawPcmSerializer, keep_alive

logger = logging.getLogger(__name__)

# Sarvam closes an STT socket that has been quiet for about half a minute. A counter that slept
# between turns is quiet for longer than that, and Sarvam's service keeps the closed client: every
# frame goes into a dead socket, so the owner's first words after a sleep are lost with no error.
# The keepalive sends 100 ms of silence that often, which keeps the socket open across a sleep; the
# reconnect below is the backstop for when the socket closes anyway.
STT_KEEPALIVE_SECONDS = 20.0
STT_KEEPALIVE_INTERVAL_SECONDS = 5.0
STT_RECONNECT_COOLDOWN_SECONDS = 2.0

# A phone's speaker reaches its own microphone a moment after the line ends, so a line heard inside
# this window is a candidate echo; one older than HELD_LINE_SECONDS is stale and is dropped.
ECHO_TAIL_SECONDS = 1.2
HELD_LINE_SECONDS = 6.0


def _words(text: str) -> set[str]:
    """The words a line is made of, for telling Meghna's own voice from the owner's.

    Sarvam picks a different case and a different punctuation mark every try, so both are dropped:
    "'हो' म्हणा." and "हो" are the same word.
    """
    return set(re.findall(r"[^\W_]+", text.lower()))


class ReconnectingSarvamSTT(SarvamSTTService):
    """Sarvam's STT service drops every frame once its socket has closed.

    The base class checks `_socket_client` only, which stays set to the dead client after an idle
    close, so the pipeline goes deaf silently. This reopens the socket before handing it the audio.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._reconnecting = False
        self._last_reconnect_at = 0.0

    def _socket_alive(self) -> bool:
        receive = self._receive_task
        return bool(self._socket_client) and receive is not None and not receive.done()

    async def _reconnect(self) -> None:
        now = time.monotonic()
        if self._reconnecting or now - self._last_reconnect_at < STT_RECONNECT_COOLDOWN_SECONDS:
            return
        self._last_reconnect_at = now
        self._reconnecting = True
        try:
            await self._disconnect()
            await self._connect()
            logger.info("Sarvam STT reconnected")
        except Exception:  # the turn still ends; the next frame tries again
            logger.exception("Sarvam STT reconnect failed")
        finally:
            self._reconnecting = False

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        if not self._socket_alive():
            await self._reconnect()
            if not self._socket_alive():
                yield None
                return
        async for frame in super().run_stt(audio):
            yield frame


@dataclass
class TurnClock:
    """When the owner stopped speaking, and when the first sound went back."""

    started_at: float | None = None
    first_audio_ms: int | None = None

    def start(self) -> None:
        self.started_at = time.perf_counter()
        self.first_audio_ms = None

    def since_start_ms(self) -> int:
        if self.started_at is None:
            return 0
        return int((time.perf_counter() - self.started_at) * 1000)


class MeghnaProcessor(FrameProcessor):
    """One turn: transcript in, spoken reply out.

    A hot line (`reply_templates`) is pushed as raw PCM straight away, skipping the TTS round trip;
    everything else goes out as text for the TTS service to speak.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        session,
        shop_id: int,
        store,
        orchestrator_factory,
        clock: TurnClock,
        control: ControlChannel,
        tts=None,
        client_setup_speech: bool = False,
    ):
        super().__init__()
        self._settings = settings
        self._session = session
        self._shop_id = shop_id
        self._store = store
        self._orchestrator_factory = orchestrator_factory
        self._clock = clock
        self._control = control
        self._tts = tts
        self._client_setup_speech = client_setup_speech
        self._setup_reply = False
        # What she is saying and what she just said: the phone's speaker reaches its own microphone,
        # so a line heard back within a breath of her speaking is her, not the owner.
        self._speaking = False
        self._echo_until = 0.0
        self._spoken: set[str] = set()
        self._held: tuple[str, float] | None = None
        self._flush: asyncio.Task | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, BotStartedSpeakingFrame):
            # The only honest "she is talking now": the audio is queued here before the phone starts
            # playing it, and it is the phone's own speaker that reaches its own microphone.
            self._speaking = True
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, BotStoppedSpeakingFrame):
            self._speaking = False
            # The speaker's tail lands after her last word, so the echo window outlives the line.
            self._echo_until = time.monotonic() + ECHO_TAIL_SECONDS
            await self.push_frame(frame, direction)
            self._take_held_soon()
            return
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            await self._heard(frame.text.strip())
            return
        await self.push_frame(frame, direction)

    async def _heard(self, text: str) -> None:
        """One transcript, unless it is Meghna's own voice coming back through the phone's mic."""
        window = self._speaking or time.monotonic() < self._echo_until
        if window and self._hears_itself(text):
            # Her read-back names the answer she wants, the speaker plays it into the microphone, and
            # those words came back as a turn: an entry was saved by her own voice, with no yes from
            # the owner (MONSTER ULTRA, 350 ms after she started asking).
            logger.info("voice echo dropped text=%r", text)
            return
        if window:
            # The owner talking over the answer: her audio is cut by the phone's interrupt, and the
            # turn waits for that instead of landing on top of a reply she has not finished.
            self._held = (text, time.monotonic())
            # The stop frame may already have arrived with no held transcript.
            if not self._speaking:
                self._take_held_soon()
            return
        await self._control.send({"type": "transcript", "text": text})
        await self._answer(text)

    def _hears_itself(self, text: str) -> bool:
        """True when every word of `text` was in the line she just spoke."""
        words = _words(text)
        return bool(words) and words <= self._spoken

    def _take_held_soon(self) -> None:
        if self._held is None:
            return
        if self._flush is not None and not self._flush.done():
            return
        self._flush = asyncio.create_task(self._take_held())

    async def _take_held(self) -> None:
        while (remaining := self._echo_until - time.monotonic()) > 0:
            await asyncio.sleep(remaining)
        if self._speaking:
            return  # the next stop frame will schedule this line
        held, self._held = self._held, None
        if held is None:
            return
        text, at = held
        if time.monotonic() - at > HELD_LINE_SECONDS:
            return
        try:
            await self._control.send({"type": "transcript", "text": text})
            await self._answer(text)
        except Exception:  # noqa: BLE001 - a held line must not die inside its own task
            logger.exception("could not take the held voice turn")

    async def _answer(self, text: str) -> None:
        # The transcript is what Sarvam heard, so it is also the evidence for which language to
        # answer in: cheap, local, and settled before the model is called.
        self._session.hear(text)
        language = self._session.language
        self._clock.start()
        # Claim the wire before any sound: the browser flushes the previous answer's audio and
        # knows which turn every following frame belongs to.
        await self._control.start_turn()
        trace: dict = {}
        # The model needs the better part of a second, and its task starts now. Nothing is spoken
        # before the answer: a filler word on every turn is the "ठीक है, ठीक है" the owner hears as
        # noise, so one turn is one spoken line.
        self._setup_reply = False
        turn = asyncio.create_task(asyncio.to_thread(self._turn, text))
        db = None
        try:
            reply, audio, trace, camera = await turn
        except Exception:  # noqa: BLE001 - a broken turn must still leave a voice in the room
            logger.exception("voice turn failed")
            reply, audio, camera = messages.anything_else(language), None, None
        finally:
            db = getattr(self, "_turn_db", None)
        # The turn pins an owned shop to the owner's primary language, so re-read it: the frame,
        # the hot recording and the TTS voice must all be the language the words are actually in.
        language = self._session.language

        # The words always go out as text: the screen shows them, and a line with no hot recording
        # is spoken from this same text by the TTS service. The language rides along so the screen's
        # own copy follows what was just spoken, and `camera` asks the phone for a still.
        # The mobile client plays setup questions through the same bounded WAV player as
        # camera responses. No second stream can arrive after the mic has reopened.
        client_speech = self._client_setup_speech and self._setup_reply and not camera
        message = {"type": "reply", "text": reply, "language": language, "camera": camera}
        if client_speech:
            message["clientSpeech"] = True
        await self._control.send(message)
        # The words she is about to say are the only signature of an echo of them.
        self._spoken = _words(reply)
        if trace:
            await self._control.send({"type": "trace", "trace": trace})
        try:
            # A camera turn is a request for a still, not an answer, and it is not spoken: the phone
            # takes the still at once and the tool's own read-back — a turn of its own, seconds later —
            # is the only line the owner hears. Speaking the ask here put it under that read-back, so
            # the answer arrived inaudible behind "shelf ke samne rakho".
            if camera or client_speech:
                return
            if audio is None:
                audio = await self._reply_audio(db, reply, language)
            if audio is not None:
                pcm, rate = audio
                await self.push_frame(OutputAudioRawFrame(audio=pcm, sample_rate=rate, num_channels=1))
            else:
                # The reply may be in a language the owner only started speaking a moment ago: the
                # TTS service was configured at session start, so it is told again before it speaks.
                await self._speak_in(language)
                # TTSSpeakFrame, never a bare TextFrame: the TTS service aggregates text into
                # sentences and holds the last one until it is told the response has ended, so a
                # lone TextFrame stopped the voice before the final words.
                await self.push_frame(TTSSpeakFrame(text=reply))
        finally:
            # The write is parked until after the sound is queued: a sale must not wait on a round
            # trip to the pooler, and the state is saved before the next turn can read it.
            if db is not None:
                try:
                    self._store.save(db, self._session)
                except Exception:  # noqa: BLE001 - the next turn reloads from the last good row
                    logger.exception("could not save the voice session")
                finally:
                    db.close()
                    self._turn_db = None

    async def _reply_audio(self, db, reply: str, language: str) -> tuple[bytes, int] | None:
        """PCM for a hot reply: memory first, the database only if this exact line was never cached."""
        from app.services import reply_templates

        cached = reply_templates.memory_audio_for_text(reply, language)
        if cached is not None or db is None:
            return cached
        try:
            return await asyncio.to_thread(reply_templates.audio_for_text, db, reply, language)
        except Exception:  # noqa: BLE001 - a missing recording just means the TTS service speaks it
            logger.warning("hot reply lookup failed", exc_info=True)
            return None

    async def _speak_in(self, language: str) -> None:
        """Point the live Sarvam TTS socket at the reply's language *and* that language's voice.

        The language alone is not enough: bulbul keeps speaking with whichever speaker it was built
        with, so a Hindi voice read the English and Marathi copy — an owner whose shop is English
        still heard Hindi in the room.
        """
        if self._tts is None:
            return
        code = LANGUAGE_CODES.get(language, "hi-IN")
        voice = self._settings.tts_speaker(language)
        current = getattr(self._tts._settings, "language", None)  # noqa: SLF001 - Pipecat has no public setter
        spoken_by = getattr(self._tts._settings, "voice", None)  # noqa: SLF001
        if current == code and spoken_by == voice:
            return
        try:
            await self._tts._update_settings(  # noqa: SLF001
                self._tts.Settings(language=code, voice=voice)  # noqa: SLF001
            )
            logger.info("tts voice=%s language=%s", voice, code)
        except Exception:  # noqa: BLE001 - the old voice is better than a silent turn
            logger.exception("could not switch the TTS voice to %s (%s)", voice, code)

    def _turn(self, text: str) -> tuple[str, tuple[bytes, int] | None, dict, str | None]:
        """Run one turn on the turn's single session; `_answer` saves and closes it.

        The session is parked on the processor rather than returned, so the caller can tell a real
        turn from a test double and only ever closes a session this method opened.
        """
        from app.services import reply_templates

        db = SessionLocal()
        self._turn_db = db
        try:
            shop = retry_once(db, lambda: db.get(Shop, self._shop_id))
            # The row, not this object, is the truth: an HTTP turn (the phone's own fallback, a
            # second tab, the other worker) may have written since the socket opened.
            retry_once(db, lambda: self._store.refresh(db, self._session))
            response = self._orchestrator_factory().handle_turn(
                db=db, shop=shop, session=self._session, transcript=text
            )
            self._setup_reply = "setup" in (getattr(response, "data", None) or {}) or (
                response.tool or ""
            ).startswith("setup_")
            audio = reply_templates.memory_audio_for_text(response.reply, self._session.language)
            logger.info(
                "voice turn status=%s tool=%s turn_ms=%s text=%r",
                response.status,
                response.tool,
                self._clock.since_start_ms(),
                text,
            )
            return response.reply, audio, dict(response.trace or {}), response.camera
        except BaseException:
            db.close()
            self._turn_db = None
            raise


class LatencyTap(FrameProcessor):
    """Times the first sound that leaves the pipeline and tells the browser about it."""

    def __init__(self, clock: TurnClock, control: ControlChannel):
        super().__init__()
        self._clock = clock
        self._control = control

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, OutputAudioRawFrame) and self._clock.first_audio_ms is None:
            if self._clock.started_at is not None:
                self._clock.first_audio_ms = self._clock.since_start_ms()
                logger.info("voice first_audio_ms=%s", self._clock.first_audio_ms)
                await self._control.send(
                    {"type": "latency", "first_audio_ms": self._clock.first_audio_ms}
                )
        await self.push_frame(frame, direction)


def build_pipeline(
    websocket,
    *,
    settings: Settings,
    session,
    shop_id: int,
    store,
    orchestrator_factory,
) -> tuple[PipelineTask, ControlChannel]:
    if not settings.sarvam_api_key:
        raise RuntimeError("SARVAM_API_KEY is required for the realtime voice pipeline")

    control = ControlChannel(websocket)
    serializer = RawPcmSerializer(on_frame=control.heard)
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=SAMPLE_RATE,
            audio_out_sample_rate=SAMPLE_RATE,
            serializer=serializer,
            # A turn ends on this much silence, locally and at once. Without it the socket waits for
            # Sarvam's server-side endpointing, which holds the reply back about a second.
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=settings.voice_stop_secs)),
        ),
    )
    stt = ReconnectingSarvamSTT(
        api_key=settings.sarvam_api_key,
        model=settings.sarvam_speech_model,
        sample_rate=SAMPLE_RATE,
        keepalive_timeout=STT_KEEPALIVE_SECONDS,
        keepalive_interval=STT_KEEPALIVE_INTERVAL_SECONDS,
    )
    tts = SarvamTTSService(
        api_key=settings.sarvam_api_key,
        settings=SarvamTTSService.Settings(
            model=settings.sarvam_tts_model,
            voice=settings.tts_speaker(session.language),
            language=LANGUAGE_CODES.get(session.language, "hi-IN"),
        ),
        sample_rate=SAMPLE_RATE,
    )
    clock = TurnClock()
    meghna = MeghnaProcessor(
        settings=settings,
        session=session,
        shop_id=shop_id,
        store=store,
        orchestrator_factory=orchestrator_factory,
        clock=clock,
        control=control,
        tts=tts,
        client_setup_speech=getattr(websocket, "query_params", {}).get("setup_speech") == "client",
    )
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            meghna,
            tts,
            LatencyTap(clock, control),
            transport.output(),
        ]
    )
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=SAMPLE_RATE,
            audio_out_sample_rate=SAMPLE_RATE,
        ),
        # A quiet shop keeps its socket: the 300 s default hung up between customers and the next
        # breath paid a reconnect. The serializer's own 45 s ping/pong still closes a dead one.
        idle_timeout_secs=None,
    )
    return task, control


async def run_voice_session(
    websocket,
    *,
    settings: Settings,
    session,
    shop_id: int,
    store,
    orchestrator_factory,
) -> None:
    task, control = build_pipeline(
        websocket,
        settings=settings,
        session=session,
        shop_id=shop_id,
        store=store,
        orchestrator_factory=orchestrator_factory,
    )
    runner = PipelineRunner(handle_sigint=False)
    run = asyncio.create_task(runner.run(task))
    pinger = asyncio.create_task(keep_alive(control, websocket))
    try:
        while not run.done() and not control.closed:
            await asyncio.sleep(0.5)
            # A closed tab leaves no frames behind; without this the pipeline outlives the socket
            # and blocks the server's shutdown.
            if websocket.client_state.name != "CONNECTED":
                break
    finally:
        pinger.cancel()
        if not run.done():
            await task.cancel()
            run.cancel()
        try:
            await run
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - teardown is best effort
            pass
