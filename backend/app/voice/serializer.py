"""Wire format for the voice websocket: binary frames are PCM16, text frames are JSON control.

No protobuf and no RTVI envelope: the browser is ours, so the wire is the smallest thing that
works. Microphone audio arrives as binary 16 kHz mono PCM16; anything the browser needs to know
(transcript, reply text, latency) arrives as a JSON string.
"""

from __future__ import annotations

import json
import logging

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
from pipecat.serializers.base_serializer import FrameSerializer

SAMPLE_RATE = 16000

logger = logging.getLogger(__name__)


class ControlChannel:
    """JSON control frames go straight to the socket.

    A TTS service downstream holds text and transport-message frames until it has audio for them
    and drops the ones it cannot speak, so everything the browser must see (transcript, reply
    words, latency) is written here instead of travelling through the pipeline.
    """

    def __init__(self, websocket):
        self._websocket = websocket

    async def send(self, message: dict) -> None:
        try:
            await self._websocket.send_text(json.dumps(message, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - a closed tab is normal and ends the session anyway
            logger.debug("control frame dropped: %s", message)


class RawPcmSerializer(FrameSerializer):
    """PCM16 in and out, JSON strings for everything else."""

    class InputParams(FrameSerializer.InputParams):
        audio_in_sample_rate: int | None = SAMPLE_RATE
        audio_out_sample_rate: int | None = SAMPLE_RATE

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
        if isinstance(data, bytes):
            return InputAudioRawFrame(audio=data, sample_rate=SAMPLE_RATE, num_channels=1)
        try:
            message = json.loads(data)
        except json.JSONDecodeError:
            return None
        if not isinstance(message, dict):
            return None
        kind = message.get("type")
        if kind == "interrupt":
            # The owner talked over the reply: drop whatever is queued downstream right now, so the
            # browser's own flush is not racing frames still in flight.
            from pipecat.frames.frames import StartInterruptionFrame

            return StartInterruptionFrame()
        if kind in {"text", "transcript"}:
            text = (message.get("text") or "").strip()
            if not text:
                return None
            # Typed input takes exactly the path a spoken turn takes.
            return TranscriptionFrame(text=text, user_id="owner", timestamp="")
        return None
