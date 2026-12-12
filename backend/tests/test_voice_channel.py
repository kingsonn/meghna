"""The two refusals the browser has to tell apart on /api/voice/ws.

Both arrive as 1013, so the reason is the whole signal: "voice off" means this deploy has no live
pipeline and the page must stay on HTTP turns, while "busy" is the runaway guard — more sockets than
one shop can have devices — and the browser should wait for a slot instead of spending a new
session. A reload is neither: the new socket takes the slot of the page it replaced.
"""

import pytest
from starlette.websockets import WebSocketDisconnect

from contextlib import suppress

from app.api import routes
from app.config import get_settings


def refused(client, session_id: str) -> WebSocketDisconnect:
    with client.websocket_connect(f"/api/voice/ws?session_id={session_id}") as socket:
        with pytest.raises(WebSocketDisconnect) as refusal:
            socket.receive_text()
    return refusal.value


def test_no_pipeline_closes_with_voice_off(client, session_id, monkeypatch):
    settings = get_settings().model_copy(update={"voice_pipeline": "browser", "sarvam_api_key": None})
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    refusal = refused(client, session_id)
    assert refusal.code == 1013
    assert refusal.reason == "voice off"


def test_a_full_shop_closes_with_busy(client, session_id, monkeypatch):
    settings = get_settings().model_copy(update={"voice_pipeline": "pipecat", "sarvam_api_key": "test-key"})
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(routes.VOICE_CONNECTIONS, "acquire", lambda shop_id, session_id, socket: (False, None))
    refusal = refused(client, session_id)
    assert refusal.code == 1013
    assert refusal.reason == "busy"


def test_a_reload_closes_the_socket_it_replaced(client, session_id, monkeypatch):
    settings = get_settings().model_copy(update={"voice_pipeline": "pipecat", "sarvam_api_key": "test-key"})
    monkeypatch.setattr(routes, "get_settings", lambda: settings)

    async def hold(websocket, **_kwargs):
        with suppress(Exception):
            while True:
                await websocket.receive_text()

    monkeypatch.setattr("app.voice.pipeline.run_voice_session", hold)
    with client.websocket_connect(f"/api/voice/ws?session_id={session_id}") as first:
        with client.websocket_connect(f"/api/voice/ws?session_id={session_id}"):
            with pytest.raises(WebSocketDisconnect) as replaced:
                first.receive_text()
    assert replaced.value.code == 4000
    assert replaced.value.reason == "replaced"
