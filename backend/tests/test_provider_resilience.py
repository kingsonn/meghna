"""Provider failure handling: bounded retries, no retry of a bad request, spoken errors."""

import json

import httpx
import pytest

from app.config import Settings
from app.providers import azure
from app.providers.openai_compat import OpenAICompatibleReasoningProvider
from app.providers.http import request_json
from app.routing.catalog import candidates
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
    provider = OpenAICompatibleReasoningProvider(
        provider_name="azure", base_url="https://example.openai.azure.com/openai/v1", api_key="", model="gpt-oss-120b"
    )
    with pytest.raises(ProviderError):
        provider.plan(transcript="do kilo cheeni", language="hi", tools=[], shop_context={}, history=[])


def test_routed_provider_accepts_every_plan_argument_the_orchestrator_sends(monkeypatch):
    """The live path (REASONING_PROVIDER=auto) sends active_skills; dropping it here 500s every turn."""
    from app.providers.base import Plan
    from app.routing import router as routing_router
    from app.routing.catalog import MODELS

    seen: dict = {}

    class Recorder:
        name = "recorder"

        def plan(self, *, transcript, language, tools, shop_context, history, active_skills=None):
            seen.update(
                transcript=transcript,
                language=language,
                tools=tools,
                shop_context=shop_context,
                history=history,
                active_skills=active_skills,
            )
            return Plan(reply="theek hai")

    monkeypatch.setattr(routing_router, "available", lambda db, task, settings: [MODELS[0]])
    monkeypatch.setattr(routing_router, "_provider_for", lambda spec, settings: Recorder())
    monkeypatch.setattr(routing_router.usage_service, "record", lambda *args, **kwargs: None)

    plan = routing_router.RoutedReasoningProvider().plan(
        transcript="do kilo cheeni bech do",
        language="hi",
        tools=[],
        shop_context={},
        history=[],
        active_skills=["sale"],
    )

    assert plan.reply == "theek hai"
    assert seen["active_skills"] == ["sale"]
    assert seen["transcript"] == "do kilo cheeni bech do"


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


def _azure(monkeypatch, handler):
    """An Azure provider whose HTTP goes to a recording mock, plus the requests it made."""
    sent: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return handler(request)

    real_client = httpx.Client
    monkeypatch.setattr(
        "app.providers.openai_compat.httpx.Client",
        lambda *args, **kwargs: real_client(transport=httpx.MockTransport(recording)),
    )
    settings = Settings(
        azure_api_key="test-key",
        azure_text_endpoint="https://meghna-ai-in.openai.azure.com",
        azure_text_deployment="gpt-oss-120b",
        reasoning_provider="azure",
    )
    return azure.reasoning(settings), sent


def test_azure_calls_the_v1_surface_with_an_api_key_and_the_deployment(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"tool": null, "arguments": {}, "reply": "ठीक है।"}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    provider, sent = _azure(monkeypatch, handler)
    plan = provider.plan(transcript="haan", language="hi", tools=[], shop_context={}, history=[])

    assert plan.reply == "ठीक है।"
    assert str(sent[0].url) == "https://meghna-ai-in.openai.azure.com/openai/v1/chat/completions"
    assert sent[0].headers["api-key"] == "test-key"
    assert "authorization" not in sent[0].headers
    body = json.loads(sent[0].content)
    assert body["model"] == "gpt-oss-120b", "Azure addresses the deployment, not the model family"
    assert body["max_tokens"] > 0, "every call is capped so one turn cannot run up the bill"


def test_azure_retries_without_json_mode_when_the_surface_refuses_it(monkeypatch):
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format is not supported for this model"})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"tool": null, "arguments": {}, "reply": "ok"}'}}]})

    provider, _ = _azure(monkeypatch, handler)
    plan = provider.plan(transcript="haan", language="hi", tools=[], shop_context={}, history=[])

    assert plan.reply == "ok"
    assert len(calls) == 2
    assert "response_format" in calls[0] and "response_format" not in calls[1]


def test_llm_priority_decides_who_answers_first_both_ways():
    azure_first = Settings(llm_priority="azure,cerebras")
    cerebras_first = Settings(llm_priority="cerebras,azure")

    assert [spec.provider for spec in candidates("plan", azure_first)] == ["azure", "cerebras"]
    assert [spec.provider for spec in candidates("plan", cerebras_first)] == ["cerebras", "azure"]
    assert [spec.provider for spec in candidates("vision", cerebras_first)] == ["cerebras", "azure"]


def test_an_unknown_provider_in_the_priority_list_is_ignored():
    settings = Settings(llm_priority="bogus, cerebras")

    assert [spec.provider for spec in candidates("plan", settings)] == ["cerebras", "azure"]


def test_a_plan_wrapped_by_the_model_is_unwrapped():
    from app.providers.base import parse_plan_json

    plan = parse_plan_json(
        '{"final": {"tool": "start_sale", "arguments": {"product_name": "चीनी", "quantity": 2}, "reply": null}}'
    )

    assert plan.tool == "start_sale"
    assert plan.arguments == {"product_name": "चीनी", "quantity": 2}


def test_an_unknown_top_level_key_does_not_lose_the_turn():
    from app.providers.base import parse_plan_json

    plan = parse_plan_json('{"tool": null, "arguments": {}, "reply": "ठीक है।", "confidence": 0.9}')

    assert plan.reply == "ठीक है।"
