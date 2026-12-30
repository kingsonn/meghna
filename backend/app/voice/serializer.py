"""Wire format for the voice websocket: binary frames are PCM16, text frames are JSON control.

No protobuf and no RTVI envelope: the browser is ours, so the wire is the smallest thing that
works. Microphone audio arrives as binary 16 kHz mono PCM16; anything the browser needs to know
(transcript, reply text, latency) arrives as a JSON string.

Every control frame carries `{v, seq, ts, turn}`. `seq` rises by one per frame on the connection,
so the browser can drop a frame that arrived out of order after a reconnect, and `turn` says which
answer the frame belongs to, so audio from a reply the owner already interrupted is never played
over the new one. `ping`/`pong` keep a half-open socket (shop Wi-Fi drops without a close frame)
from looking alive forever.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from pipecat.frames.frames import (
    AudioRawFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    TextFrame,
    TranscriptionFrame,
)

try:  # pipecat renamed this frame and 1.18 dropped the old name entirely
    from pipecat.frames.frames import InterruptionFrame
except ImportError:  # pragma: no cover - only on a pipecat older than the rename
    from pipecat.frames.frames import StartInterruptionFrame as InterruptionFrame
from pipecat.serializers.base_serializer import FrameSerializer

SAMPLE_RATE = 16000

PING_SECONDS = 15.0
DEAD_AFTER_SECONDS = 45.0

logger = logging.getLogger(__name__)


class ControlChannel:
    """JSON control frames go straight to the socket, stamped with their place on the wire.

    A TTS service downstream holds text and transport-message frames until it has audio for them
    and drops the ones it cannot speak, so everything the browser must see (transcript, reply
    words, latency) is written here instead of travelling through the pipeline.
    """

    def __init__(self, websocket):
        self._websocket = websocket
        self._seq = 0
        self._turn = 0
        self._last_heard = time.monotonic()
        self.closed = False

    @property
    def turn(self) -> int:
        return self._turn

    def heard(self) -> None:
        """Anything at all from the browser — audio, a pong, a typed turn — proves it is alive."""
        self._last_heard = time.monotonic()

    def silent_for(self) -> float:
        return time.monotonic() - self._last_heard

    async def start_turn(self) -> int:
        """Begin a new answer. The browser flushes anything still playing from the old one."""
        self._turn += 1
        await self.send({"type": "turn", "turn": self._turn})
        return self._turn

    async def send(self, message: dict) -> None:
        self._seq += 1
        envelope = dict(message)
        envelope.update(v=2, seq=self._seq, ts=int(time.time() * 1000), turn=self._turn)
        try:
            await self._websocket.send_text(json.dumps(envelope, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - a closed tab is normal and ends the session anyway
            self.closed = True
            logger.debug("control frame dropped: %s", message)


class Connections:
    """Which socket holds each session, and how many one shop has open.

    A phone that reloads connects again before the page it replaced has let go, so a new socket for
    a session that is already open takes the slot over — the caller closes the socket it replaced —
    instead of being refused. Reloading five times in a row then costs the shop nothing. A second
    pipeline still never runs against the same session: the socket is replaced, not added.
    MAX_PER_SHOP is the runaway guard that remains for genuinely different devices.
    """

    MAX_PER_SHOP = 6

    def __init__(self) -> None:
        self._live: dict[int, dict[str, object]] = {}

    def acquire(self, shop_id: int, session_id: str, socket: object) -> tuple[bool, object | None]:
        """Take this socket's slot; hand back the socket it replaced, if there was one."""
        held = self._live.get(shop_id) or {}
        replaced = held.get(session_id)
        if replaced is None and len(held) >= self.MAX_PER_SHOP:
            return False, None
        held[session_id] = socket
        self._live[shop_id] = held
        return True, replaced

    def release(self, shop_id: int, session_id: str, socket: object) -> None:
        """Give the slot back — only if this socket still holds it.

        The pipeline of a replaced socket ends moments later and releases nothing: its session
        belongs to the newer socket now, and dropping that would let a third one in on top of it.
        """
        held = self._live.get(shop_id)
        if not held or held.get(session_id) is not socket:
            return
        held.pop(session_id, None)
        if not held:
            self._live.pop(shop_id, None)

    def count(self, shop_id: int) -> int:
        return len(self._live.get(shop_id, {}))


async def keep_alive(
    control: ControlChannel,
    websocket,
    *,
    interval: float = PING_SECONDS,
    timeout: float = DEAD_AFTER_SECONDS,
) -> None:
    """Ping every 15 s; close the socket after 45 s with nothing back.

    A Wi-Fi drop sends no close frame, so without this the server holds a dead socket (and its
    pipeline) until TCP gives up, and the browser cannot tell a frozen line from a thinking one.
    """
    while not control.closed:
        await asyncio.sleep(interval)
        if control.silent_for() > timeout:
            logger.info("voice socket silent for %.0fs, closing", control.silent_for())
            control.closed = True
            try:
                await websocket.close(code=1001)
            except Exception:  # noqa: BLE001 - already gone is the same outcome
                pass
            return
        await control.send({"type": "ping"})


class RawPcmSerializer(FrameSerializer):
    """PCM16 in and out, JSON strings for everything else."""

    class InputParams(FrameSerializer.InputParams):
        audio_in_sample_rate: int | None = SAMPLE_RATE
        audio_out_sample_rate: int | None = SAMPLE_RATE

    def __init__(self, params: FrameSerializer.InputParams | None = None, *, on_frame=None):
        super().__init__(params)
        self._on_frame = on_frame

    async def serialize(self, frame: Frame) -> list[str | bytes]:
        if isinstance(frame, (OutputAudioRawFrame, AudioRawFrame)):
            audio = await self._resample_audio_out(frame)
            return [audio] if audio else []
        if isinstance(frame, OutputTransportMessageFrame):
            message = frame.message
            return [message if isinstance(message, str) else json.dumps(message)]
        if isinstance(frame, TextFrame):
            # MeghnaProcessor already sent the transcript and one sequenced reply through
            # ControlChannel. Pipecat echoes both aggregate and spoken text during synthesis.
            # Forwarding these again restarts playback and reopens capture mid-answer.
            return []
        if isinstance(frame, EndFrame):
            return [json.dumps({"type": "closed"})]
        return []

    async def deserialize(self, data: str | bytes) -> list[Frame]:
        if self._on_frame is not None:
            self._on_frame()
        if isinstance(data, bytes):
            return [InputAudioRawFrame(audio=data, sample_rate=SAMPLE_RATE, num_channels=1)]
        try:
            message = json.loads(data)
        except json.JSONDecodeError:
            return []
        if not isinstance(message, dict):
            return []
        kind = message.get("type")
        if not isinstance(kind, str):
            return []
        if kind in {"pong", "ping"}:
            # Liveness only: the browser answers the server's ping, and its own ping is answered
            # here so a phone behind a proxy that buffers can prove the line both ways.
            return []
        if kind == "interrupt":
            # The owner talked over the reply: drop whatever is queued downstream right now, so the
            # browser's own flush is not racing frames still in flight.
            return [InterruptionFrame()]
        if kind in {"text", "transcript"}:
            raw = message.get("text")
            text = raw.strip() if isinstance(raw, str) else ""
            if not text:
                return []
            # Typed input takes exactly the path a spoken turn takes.
            return [TranscriptionFrame(text=text, user_id="owner", timestamp="")]
        return []
