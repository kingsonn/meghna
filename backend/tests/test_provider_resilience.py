"""Provider failure handling: bounded retries, no retry of a bad request, spoken errors."""

import httpx
import pytest

from app.providers.gemini import GeminiReasoningProvider
from app.providers.http import request_json
from app.services.errors import ProviderError


def client_with(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_retries_a_busy_provider_then_succeeds():
    calls = []

    def handler(request):
        calls.append(request.url)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json={"ok": True})

    body = request_json(client_with(handler), "POST", "https://provider.test/x", provider="test", backoff_seconds=0)
    assert body == {"ok": True}
    assert len(calls) == 2


def test_does_not_retry_a_rejected_request():
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(400, json={"error": "bad key"})

    with pytest.raises(ProviderError):
        request_json(client_with(handler), "POST", "https://provider.test/x", provider="test", backoff_seconds=0)
    assert len(calls) == 1


def test_retries_a_dropped_connection():
    calls = []

    def handler(request):
        calls.append(request.url)
        if len(calls) < 3:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(200, json={"ok": True})

    body = request_json(client_with(handler), "POST", "https://provider.test/x", provider="test", backoff_seconds=0)
    assert body == {"ok": True}
    assert len(calls) == 3


def test_gives_up_with_a_provider_error_after_its_attempts():
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(502, text="upstream down")

    with pytest.raises(ProviderError):
        request_json(
            client_with(handler),
            "POST",
            "https://provider.test/x",
            provider="test",
            attempts=2,
            backoff_seconds=0,
        )
    assert len(calls) == 2


def test_missing_key_fails_before_any_network_call():
    provider = GeminiReasoningProvider(api_key="", model="gemini-2.5-flash")
    with pytest.raises(ProviderError):
        provider.plan(transcript="do kilo cheeni", language="hi", tools=[], shop_context={}, history=[])


def test_provider_failure_is_spoken_in_the_worker_language(client, monkeypatch):
    from app.api import routes

    class Broken:
        name = "broken"

        def plan(self, **kwargs):
            raise ProviderError("all attempts failed")

    monkeypatch.setattr(routes.orchestrator, "reasoning", Broken())
    session = client.post("/api/sessions", params={"language": "mr"}).json()["session_id"]
    response = client.post(f"/api/sessions/{session}/turn", data={"text": "दोन किलो साखर विकली"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "error"
    assert body["error_code"] == "provider_error"
    assert "समजणारी सेवा" in body["reply"]
    assert body["language"] == "mr"


def test_sarvam_sends_the_clip_with_the_spoken_language_and_keeps_the_words():
    """Sarvam must be asked in the language being spoken, and its transcript used verbatim."""
    from app.providers.sarvam import SarvamSpeechProvider

    seen: dict = {}

    def handler(request):
        seen["key"] = request.headers.get("api-subscription-key")
        body = request.read().decode("utf-8", "ignore")
        seen["body"] = body
        return httpx.Response(200, json={"transcript": "दो किलो चीनी का स्टॉक जोड़ दो।", "language_code": "hi-IN"})

    provider = SarvamSpeechProvider(
        api_key="test-key", model="saaras:v4", attempts=1, transport=httpx.MockTransport(handler)
    )
    heard = provider.transcribe(audio=b"\x00\x01", filename="turn.webm", language="hi")

    assert heard.text == "दो किलो चीनी का स्टॉक जोड़ दो।"
    assert heard.language == "hi"
    assert seen["key"] == "test-key"
    assert 'name="language_code"\r\n\r\nhi-IN' in seen["body"]
    assert 'name="mode"\r\n\r\ntranscribe' in seen["body"]
    assert 'name="model"\r\n\r\nsaaras:v4' in seen["body"]


def test_sarvam_marathi_markers_win_over_the_language_it_reported():
    from app.providers.sarvam import SarvamSpeechProvider

    def handler(request):
        return httpx.Response(200, json={"transcript": "दोन किलो साखर टाका", "language_code": "mr-IN"})

    provider = SarvamSpeechProvider(
        api_key="test-key", model="saarika:v2.5", attempts=1, transport=httpx.MockTransport(handler)
    )
    assert provider.transcribe(audio=b"\x00\x01", filename="turn.webm", language="hi").language == "mr"


def test_sarvam_without_a_key_fails_before_any_call():
    from app.providers.sarvam import SarvamSpeechProvider

    provider = SarvamSpeechProvider(api_key="", model="saarika:v2.5")
    with pytest.raises(ProviderError):
        provider.transcribe(audio=b"\x00\x01", filename="turn.webm", language="hi")
