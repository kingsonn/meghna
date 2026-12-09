"""The Pipecat pipeline: microphone in, Sarvam STT, the orchestrator, Sarvam TTS, speaker out.

The orchestrator is unchanged — a websocket turn and an HTTP turn run the same `handle_turn`, so
a tool call behaves identically whichever door it came through. What this module adds is the parts
the browser cannot do: streaming transcription, interruption, and a reply that starts playing in
one audio chunk instead of waiting for a synthesized file.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from pipecat.frames.frames import (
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
from app.db import SessionLocal, turn_scope
from app.models import Shop
from app.services import reply_templates
from app.services.reply_templates import LANGUAGE_CODES
from app.voice.serializer import SAMPLE_RATE, ControlChannel, RawPcmSerializer, keep_alive

logger = logging.getLogger(__name__)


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

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            text = frame.text.strip()
            await self._control.send({"type": "transcript", "text": text})
            await self._answer(text)
            return
        await self.push_frame(frame, direction)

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
        # The model needs the better part of a second. Its task starts now, and if it is still
        # thinking after the ack delay, the owner hears one warm word from memory instead of silence.
        turn = asyncio.create_task(asyncio.to_thread(self._turn, text))
        ack = self._ack_audio(language)
        if ack is not None and self._settings.voice_ack_delay_secs > 0:
            await asyncio.wait({turn}, timeout=self._settings.voice_ack_delay_secs)
            if not turn.done():
                await self.push_frame(OutputAudioRawFrame(audio=ack[0], sample_rate=ack[1], num_channels=1))
        db = None
        try:
            reply, audio, trace, camera = await turn
        except Exception:  # noqa: BLE001 - a broken turn must still leave a voice in the room
            logger.exception("voice turn failed")
            reply, audio, camera = messages.anything_else(language), None, None
        finally:
            db = getattr(self, "_turn_db", None)

        # The words always go out as text: the screen shows them, and a line with no hot recording
        # is spoken from this same text by the TTS service. The language rides along so the screen's
        # own copy follows what was just spoken, and `camera` asks the phone for a still.
        await self._control.send(
            {"type": "reply", "text": reply, "language": language, "camera": camera}
        )
        if trace:
            await self._control.send({"type": "trace", "trace": trace})
        try:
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

    def _ack_audio(self, language: str) -> tuple[bytes, int] | None:
        """The short "ठीक है।" from process memory (loaded at boot), or None when it was never made."""
        from app.services import reply_templates

        return reply_templates.memory_audio_for("ack", language)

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
        """Point the live Sarvam TTS socket at the language the reply is actually written in."""
        if self._tts is None:
            return
        code = LANGUAGE_CODES.get(language, "hi-IN")
        if getattr(self._tts._settings, "language", None) == code:  # noqa: SLF001 - Pipecat has no public setter
            return
        try:
            await self._tts._update_settings(self._tts.Settings(language=code))  # noqa: SLF001
        except Exception:  # noqa: BLE001 - the old voice is better than a silent turn
            logger.exception("could not switch the TTS language to %s", code)

    def _turn(self, text: str) -> tuple[str, tuple[bytes, int] | None, dict, str | None]:
        """Run one turn on the turn's single session; `_answer` saves and closes it.

        The session is parked on the processor rather than returned, so the caller can tell a real
        turn from a test double and only ever closes a session this method opened.
        """
        from app.services import reply_templates

        db = SessionLocal()
        self._turn_db = db
        try:
            shop = db.get(Shop, self._shop_id)
            response = self._orchestrator_factory().handle_turn(
                db=db, shop=shop, session=self._session, transcript=text
            )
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
    stt = SarvamSTTService(
        api_key=settings.sarvam_api_key,
        model=settings.sarvam_speech_model,
        sample_rate=SAMPLE_RATE,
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
