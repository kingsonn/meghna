"""The two refusals the browser has to tell apart on /api/voice/ws.

Both arrive as 1013, so the reason is the whole signal: "voice off" means this deploy has no live
pipeline and the page must stay on HTTP turns, while "busy" means the shop's slots are taken — almost
always by the socket of the page that was just reloaded — and the browser should wait for that slot
instead of spending a new session.
"""

import pytest
from starlette.websockets import WebSocketDisconnect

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
    monkeypatch.setattr(routes.VOICE_CONNECTIONS, "acquire", lambda shop_id: False)
    refusal = refused(client, session_id)
    assert refusal.code == 1013
    assert refusal.reason == "busy"
