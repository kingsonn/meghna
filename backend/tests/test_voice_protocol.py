"""The voice wire: what the browser can rely on when a shop's Wi-Fi blinks.

Nothing here needs a Sarvam key or a real socket. The three promises the browser depends on:
every control frame says where it belongs on the connection (`seq`, `ts`) and in the conversation
(`turn`), a silent socket is found and closed, and one shop cannot open a fourth pipeline.
"""

import asyncio
import json

from app.voice.serializer import ControlChannel, Connections, RawPcmSerializer, keep_alive


class FakeSocket:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed: list[int] = []
        self.fail = False

    async def send_text(self, text: str) -> None:
        if self.fail:
            raise RuntimeError("socket is gone")
        self.sent.append(text)

    async def close(self, code: int = 1000) -> None:
        self.closed.append(code)

    def frames(self) -> list[dict]:
        return [json.loads(text) for text in self.sent]


def test_every_control_frame_carries_its_place_on_the_wire():
    socket = FakeSocket()
    control = ControlChannel(socket)

    async def run() -> None:
        await control.start_turn()
        await control.send({"type": "transcript", "text": "do kilo chawal"})
        await control.start_turn()
        await control.send({"type": "reply", "text": "twenty rupees"})

    asyncio.run(run())

    frames = socket.frames()
    assert [frame["seq"] for frame in frames] == [1, 2, 3, 4]
    assert [frame["turn"] for frame in frames] == [1, 1, 2, 2]
    assert all(frame["v"] == 2 for frame in frames)
    assert frames[0]["type"] == "turn" and frames[2]["turn"] == 2
    assert frames[0]["ts"] <= frames[-1]["ts"]


def test_a_closed_socket_is_not_retried_forever():
    socket = FakeSocket()
    socket.fail = True
    control = ControlChannel(socket)

    asyncio.run(control.send({"type": "reply", "text": "hello"}))
    assert control.closed is True


def test_a_silent_socket_is_closed_after_the_timeout():
    socket = FakeSocket()
    control = ControlChannel(socket)
    control._last_heard -= 60  # nothing back for a minute, like a shop that lost its Wi-Fi

    asyncio.run(keep_alive(control, socket, interval=0.01, timeout=45))

    assert control.closed is True
    assert socket.closed == [1001]


def test_the_heartbeat_pings_and_keeps_a_live_socket():
    socket = FakeSocket()
    control = ControlChannel(socket)

    async def run() -> None:
        task = asyncio.create_task(keep_alive(control, socket, interval=0.01, timeout=45))
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(run())

    pings = [frame for frame in socket.frames() if frame["type"] == "ping"]
    assert len(pings) >= 2
    assert socket.closed == []


def test_one_shop_has_a_slot_per_device_and_a_guard_above_them():
    connections = Connections()
    sockets = [object() for _ in range(Connections.MAX_PER_SHOP)]
    taken = [connections.acquire(7, f"session-{index}", socket)[0] for index, socket in enumerate(sockets)]
    assert taken == [True] * len(sockets)
    assert connections.count(7) == Connections.MAX_PER_SHOP
    assert connections.acquire(7, "one-too-many", object()) == (False, None), "the guard refuses a new device"
    connections.release(7, "session-0", sockets[0])
    assert connections.acquire(7, "a-freed-slot", object())[0] is True, "a closed tab gives its slot back"


def test_the_wire_speaks_json_and_pcm_and_nothing_else():
    serializer = RawPcmSerializer()
    heard: list[int] = []
    serializer._on_frame = lambda: heard.append(1)

    async def run() -> None:
        audio, = await serializer.serialize(_audio_frame())
        assert isinstance(audio, bytes) and audio
        # Speech synthesis may emit several copies. Only ControlChannel owns reply messages.
        from pipecat.frames.frames import TTSTextFrame
        assert await serializer.serialize(_text_frame("namaste")) == []
        assert await serializer.serialize(TTSTextFrame(text="namaste", text_type="sentence")) == []

        pcm, = await serializer.deserialize(b"\x00\x01" * 480)
        assert pcm is not None and pcm.sample_rate == 16000, "audio is 16 kHz mono PCM16"
        assert await serializer.deserialize(json.dumps({"type": "pong"})) == []
        assert await serializer.deserialize("not json") == []
        typed, = await serializer.deserialize(json.dumps({"type": "text", "text": " dus packet "}))
        assert typed is not None and typed.text == "dus packet"
        assert await serializer.deserialize(json.dumps({"type": "text", "text": "  "})) == []

    asyncio.run(run())
    assert heard, "every inbound frame tells the watchdog the phone is alive"


def test_an_interrupt_is_a_frame_the_pipeline_knows():
    """Talking over a reply must not end the session: pipecat 1.18 renamed this frame, and a lazy
    import of the old name raised inside the transport's receive loop, which dropped the socket."""
    from pipecat.frames.frames import InterruptionFrame

    serializer = RawPcmSerializer()

    async def run() -> None:
        frame, = await serializer.deserialize(json.dumps({"type": "interrupt"}))
        assert isinstance(frame, InterruptionFrame), "a tap-to-stop is an interruption, not a drop"

    asyncio.run(run())


def _audio_frame():
    from pipecat.frames.frames import OutputAudioRawFrame

    return OutputAudioRawFrame(audio=b"\x00\x00" * 480, sample_rate=16000, num_channels=1)


def _text_frame(text: str):
    from pipecat.frames.frames import TextFrame

    return TextFrame(text=text)
