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
    """How many voice sockets one shop has open. A phone that reconnects twice must not run two
    pipelines against the same session, and a stuck tab must not hold a slot forever."""

    MAX_PER_SHOP = 3

    def __init__(self) -> None:
        self._open: dict[int, int] = {}

    def acquire(self, shop_id: int) -> bool:
        count = self._open.get(shop_id, 0)
        if count >= self.MAX_PER_SHOP:
            return False
        self._open[shop_id] = count + 1
        return True

    def release(self, shop_id: int) -> None:
        count = self._open.get(shop_id, 0) - 1
        if count > 0:
            self._open[shop_id] = count
        else:
            self._open.pop(shop_id, None)

    def count(self, shop_id: int) -> int:
        return self._open.get(shop_id, 0)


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

    async def serialize(self, frame: Frame) -> str | bytes | None:
        if isinstance(frame, (OutputAudioRawFrame, AudioRawFrame)):
            audio = await self._resample_audio_out(frame)
            return audio or None
        if isinstance(frame, OutputTransportMessageFrame):
            message = frame.message
            return message if isinstance(message, str) else json.dumps(message)
        if isinstance(frame, TranscriptionFrame):
            return json.dumps({"type": "transcript", "text": frame.text}, ensure_ascii=False)
        if isinstance(frame, TextFrame):
            return json.dumps({"type": "reply", "text": frame.text}, ensure_ascii=False)
        if isinstance(frame, EndFrame):
            return json.dumps({"type": "closed"})
        return None

    async def deserialize(self, data: str | bytes) -> Frame | None:
        if self._on_frame is not None:
            self._on_frame()
        if isinstance(data, bytes):
            return InputAudioRawFrame(audio=data, sample_rate=SAMPLE_RATE, num_channels=1)
        try:
            message = json.loads(data)
        except json.JSONDecodeError:
            return None
        if not isinstance(message, dict):
            return None
        kind = message.get("type")
        if kind in {"pong", "ping"}:
            # Liveness only: the browser answers the server's ping, and its own ping is answered
            # here so a phone behind a proxy that buffers can prove the line both ways.
            return None
        if kind == "interrupt":
            # The owner talked over the reply: drop whatever is queued downstream right now, so the
            # browser's own flush is not racing frames still in flight.
            return InterruptionFrame()
        if kind in {"text", "transcript"}:
            text = (message.get("text") or "").strip()
            if not text:
                return None
            # Typed input takes exactly the path a spoken turn takes.
            return TranscriptionFrame(text=text, user_id="owner", timestamp="")
        return None
