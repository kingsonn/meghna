"""Provider failure handling: bounded retries, no retry of a bad request, spoken errors."""

import json

import httpx
import pytest

from app.config import Settings
from app.providers import azure
from app.providers.openai_compat import OpenAICompatibleClient, OpenAICompatibleReasoningProvider
from app.providers.http import new_client, request_json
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


def test_reasoning_effort_defaults_follow_the_task():
    """Thinking is decoded before the first word, so every task asks for none; each is overridable."""
    settings = Settings(_env_file=None)

    assert settings.effort_for("quick") == "none"
    assert settings.effort_for("plan") == "none"
    assert settings.effort_for("vision") == "none"

    tuned = Settings(_env_file=None, reasoning_effort_plan="medium")
    assert tuned.effort_for("plan") == "medium"


def test_the_router_sends_the_effort_of_the_turns_task(monkeypatch):
    """A "haan theek hai" is a quick turn: it must not pay for the planner's reasoning."""
    from app.routing import router as router_module
    from app.routing.catalog import MODELS

    sent: list[dict] = []
    provider = OpenAICompatibleReasoningProvider(
        provider_name="azure",
        base_url="https://example.test/openai/v1",
        api_key="test-key",
        model="gpt-6-luna",
        reasoning_effort="low",
    )

    def fake_chat(payload):
        sent.append(payload)
        return {
            "choices": [{"message": {"content": '{"tool": "get_shop_info", "arguments": {}, "reply": "ok"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    monkeypatch.setattr(provider, "_chat", fake_chat)
    monkeypatch.setattr(router_module, "available", lambda db, task, settings: [MODELS[0]])
    monkeypatch.setattr(router_module, "_provider_for", lambda spec, settings: provider)
    monkeypatch.setattr(router_module.usage_service, "record", lambda *args, **kwargs: None)

    router_module.RoutedReasoningProvider().plan(
        transcript="haan theek hai", language="hi", tools=[], shop_context={}, history=[]
    )

    assert sent[0]["reasoning_effort"] == "none"


def test_reasoning_tokens_are_logged_so_the_win_is_measured(caplog):
    provider = OpenAICompatibleReasoningProvider(
        provider_name="azure",
        base_url="https://example.test/openai/v1",
        api_key="test-key",
        model="gpt-6-luna",
        reasoning_effort="low",
    )
    body = {
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 120,
            "completion_tokens_details": {"reasoning_tokens": 96},
        }
    }

    with caplog.at_level("INFO"):
        tokens = provider._tokens(body)

    assert tokens == (100, 120)
    assert "96" in caplog.text and "reasoning" in caplog.text


def test_a_refused_effort_is_a_warning_not_a_silent_slowdown(monkeypatch, caplog):
    """gpt-6-luna falling back to its own default is a slower turn; it must show in the log."""
    calls: list[dict] = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: reasoning_effort"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})

    monkeypatch.setattr(
        "app.providers.openai_compat.shared_client",
        lambda timeout: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    provider = OpenAICompatibleReasoningProvider(
        provider_name="azure",
        base_url="https://example.test/openai/v1",
        api_key="test-key",
        model="gpt-6-luna",
        reasoning_effort="none",
    )

    with caplog.at_level("WARNING"):
        provider._chat({"model": "gpt-6-luna", "messages": [], "reasoning_effort": "none"})

    assert "reasoning_effort" not in calls[-1]
    assert "refused reasoning_effort" in caplog.text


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


def _azure(monkeypatch, handler, deployment="gpt-oss-120b"):
    """An Azure provider whose HTTP goes to a recording mock, plus the requests it made."""
    sent: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return handler(request)

    real_client = httpx.Client
    monkeypatch.setattr(
        "app.providers.openai_compat.shared_client",
        lambda *args, **kwargs: real_client(transport=httpx.MockTransport(recording)),
    )
    settings = Settings(
        azure_api_key="test-key",
        azure_text_endpoint="https://meghna-ai-in.openai.azure.com",
        azure_text_deployment=deployment,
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


def test_a_bracketed_ipv6_no_proxy_entry_does_not_stop_the_client(monkeypatch):
    """Some container runtimes set NO_PROXY=...,::1,[::1]; httpx rejects '[::1]' when a client is
    built, which used to fail every model call before a request was sent."""
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.test:3128")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,::1,[::1]")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1,::1,[::1]")
    monkeypatch.delenv("ALL_PROXY", raising=False)

    with pytest.raises(httpx.InvalidURL):
        httpx.Client(timeout=5.0)

    with new_client(timeout=5.0) as client:
        assert client.build_request("GET", "https://meghna-ai-in.services.ai.azure.com").url.host


def test_a_model_that_answers_with_nothing_is_a_failure_not_an_answer(monkeypatch):
    """No tool, no steps, no words: the next model gets the turn instead of "I did not catch that"."""
    from app.providers.base import Plan
    from app.routing import router as router_module
    from app.routing.catalog import ModelSpec

    specs = [
        ModelSpec(
            key="first", provider="azure", model="m1", label="First", tasks=("plan",), weight=1.0,
            calls_per_day=10, tokens_per_day=10, credit_budget=10, typical_latency_ms=100, note="",
        ),
        ModelSpec(
            key="second", provider="azure", model="m2", label="Second", tasks=("plan",), weight=1.0,
            calls_per_day=10, tokens_per_day=10, credit_budget=10, typical_latency_ms=100, note="",
        ),
    ]
    answers = iter([Plan(), Plan(tool="get_shop_info", arguments={}, reply="")])

    class Silent:
        def plan(self, **kwargs):
            return next(answers)

    monkeypatch.setattr(router_module, "available", lambda db, task, settings: specs)
    monkeypatch.setattr(router_module, "_provider_for", lambda spec, settings: Silent())
    monkeypatch.setattr(router_module.usage_service, "record", lambda *a, **k: None)

    plan = router_module.RoutedReasoningProvider().plan(
        transcript="kitna bacha hai", language="hi", tools=[], shop_context={}, history=[]
    )

    assert plan.tool == "get_shop_info"


def test_a_model_over_budget_is_skipped_with_the_reason_and_a_since(monkeypatch):
    """Regression: the router used to drop an exhausted model silently, which looked like Azure
    being broken. Now the skip is logged with numbers and /api/routing says 'exhausted since'."""
    from app.routing import router as router_module
    from app.routing.catalog import ModelSpec

    spec = ModelSpec(
        key="azure-oss", provider="azure", model="gpt-oss-120b", label="Azure gpt-oss",
        tasks=("plan",), weight=0.5, calls_per_day=10, tokens_per_day=50,
        credit_budget=10, typical_latency_ms=700, note="",
    )
    used = {"calls": 3, "tokens_in": 900, "tokens_out": 40, "credits": 0, "failures": 0}

    assert router_module._over_budget(spec, used) == "token budget 940/50"

    settings = Settings(azure_api_key="test-key", azure_text_endpoint="https://example.test")
    totals = {(spec.provider, spec.model): used}
    monkeypatch.setattr(router_module, "candidates", lambda task, settings: [spec])
    monkeypatch.setattr(router_module, "_today_totals", lambda db: totals)
    picked = router_module.available(None, "plan", settings)
    assert [s.key for s in picked if s.provider == "azure"] == []  # azure skipped, over budget
    assert router_module._exhausted_since.get("azure-oss") is not None

    monkeypatch.setattr(router_module.usage_service, "recent", lambda db, limit=14: [])
    # The row's own budget is huge; pin the gate so the report shows the exhausted state itself.
    monkeypatch.setattr(router_module, "_over_budget", lambda spec, used: "token budget 940/50")
    report = router_module.report(None, settings)
    row = next(m for m in report.models if m.provider == "azure" and m.model == "gpt-6-luna")
    assert row.status == "exhausted"
    assert row.exhausted_since is not None

    router_module.reset_state()
    assert router_module._exhausted_since == {}


def test_the_usage_ledger_charges_the_tokens_the_api_reported(monkeypatch):
    """Regression: the ledger used to charge a len//4 estimate for the prompt; now the usage block
    from the provider wins when it reports one."""
    from app.providers.base import Plan
    from app.routing import router as router_module
    from app.routing.catalog import MODELS

    spec = MODELS[0]
    captured = {}

    def fake_record(db, **kwargs):
        captured.update(kwargs)

    class Recorder:
        last_usage = (16345, 212)

        def plan(self, **kwargs):
            return Plan(tool="get_shop_info", arguments={}, reply="ok")

    monkeypatch.setattr(router_module, "available", lambda db, task, settings: [spec])
    monkeypatch.setattr(router_module, "_provider_for", lambda spec, settings: Recorder())
    monkeypatch.setattr(router_module.usage_service, "record", fake_record)

    router_module.RoutedReasoningProvider().plan(
        transcript="namaste", language="hi", tools=[], shop_context={}, history=[]
    )

    assert captured["tokens_in"] == 16345
    assert captured["tokens_out"] == 212


def test_the_ledger_falls_back_to_the_estimate_when_no_usage_is_reported(monkeypatch):
    from app.providers.base import Plan
    from app.routing import router as router_module
    from app.routing.catalog import MODELS

    spec = MODELS[0]
    captured = {}

    def fake_record(db, **kwargs):
        captured.update(kwargs)

    class Recorder:
        last_usage = None

        def plan(self, **kwargs):
            return Plan(tool="get_shop_info", arguments={}, reply="ok")

    monkeypatch.setattr(router_module, "available", lambda db, task, settings: [spec])
    monkeypatch.setattr(router_module, "_provider_for", lambda spec, settings: Recorder())
    monkeypatch.setattr(router_module.usage_service, "record", fake_record)

    router_module.RoutedReasoningProvider().plan(
        transcript="namaste", language="hi", tools=[], shop_context={}, history=[]
    )

    assert captured["tokens_in"] > 0  # the len//4 estimate still ran
    assert captured["tokens_in"] != 16345


def test_a_stale_env_timeout_cannot_starve_the_paid_model():
    """4 s dropped every slow Azure turn (it answers in 2.5-5 s, tail 23 s) and the owner heard the
    free fallback. The floor is in the settings themselves, so an old .env cannot do it again."""
    settings = Settings(
        _env_file=None, provider_timeout_seconds=4, plan_deadline_seconds=6, vision_timeout_seconds=4
    )

    assert settings.provider_timeout_seconds >= 10
    assert settings.plan_deadline_seconds >= 15
    assert settings.vision_timeout_seconds >= 15
    # A deliberate, workable value is passed through untouched.
    generous = Settings(_env_file=None, provider_timeout_seconds=40, plan_deadline_seconds=45)
    assert (generous.provider_timeout_seconds, generous.plan_deadline_seconds) == (40, 45)


def test_the_camera_reads_with_the_planning_deployment(monkeypatch):
    """One Azure model does both jobs: a leftover AZURE_VISION_DEPLOYMENT=vision in a local .env used
    to pin the camera to gpt-4.1-mini, so the shop ran two models without anyone asking."""
    monkeypatch.setenv("AZURE_VISION_DEPLOYMENT", "vision")

    settings = Settings(
        _env_file=None,
        azure_api_key="test-key",
        azure_text_endpoint="https://meghna-ai-in.services.ai.azure.com",
        azure_text_deployment="gpt-6-luna",
    )
    reader = azure.vision(settings)

    assert reader.model == "gpt-6-luna"
    assert reader.base_url == "https://meghna-ai-in.services.ai.azure.com/openai/v1"


def test_a_camera_read_asks_the_azure_planner_first():
    settings = Settings(_env_file=None, llm_priority="azure,cerebras")

    first = candidates("vision", settings)[0]

    assert (first.key, first.model) == ("azure-oss", "gpt-6-luna")
    assert all(spec.model != "gpt-4.1-mini" for spec in candidates("vision", settings))


def test_a_models_refusals_survive_a_restart(tmp_path, monkeypatch):
    """A new container paid the two refused round trips again on its first turn (~700 ms), because
    the learning lived only in the process. It is written next to the model key and read before the
    first call."""
    from app.providers import openai_compat

    learned = tmp_path / "learned.json"
    learned.write_text(
        json.dumps(
            [
                {
                    "endpoint": "https://azure.test",
                    "model": "gpt-6-luna",
                    "completion_tokens": True,
                    "no_temperature": True,
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(openai_compat, "learned_path", lambda: learned)
    monkeypatch.setattr(openai_compat.OpenAICompatibleClient, "_learned", {})
    monkeypatch.setattr(openai_compat.OpenAICompatibleClient, "_learned_loaded", False)

    client = openai_compat.OpenAICompatibleClient(
        provider_name="azure", base_url="https://azure.test", api_key="k", model="gpt-6-luna"
    )
    assert client._completion_tokens and client._no_temperature


def test_a_learned_refusal_is_written_for_the_next_process(tmp_path, monkeypatch):
    from app.providers import openai_compat

    learned = tmp_path / "nested" / "learned.json"
    monkeypatch.setattr(openai_compat, "learned_path", lambda: learned)
    monkeypatch.setattr(openai_compat.OpenAICompatibleClient, "_learned", {})
    monkeypatch.setattr(openai_compat.OpenAICompatibleClient, "_learned_loaded", False)

    client = openai_compat.OpenAICompatibleClient(
        provider_name="azure", base_url="https://azure.test", api_key="k", model="gpt-6-luna"
    )
    client._learned[client._learned_key] = (True, False, True)
    client._save_learned()

    written = json.loads(learned.read_text(encoding="utf-8"))
    assert written == [
        {
            "endpoint": "https://azure.test",
            "model": "gpt-6-luna",
            "completion_tokens": True,
            "no_temperature": False,
            "prompt_cache": True,
        }
    ]


def _fresh_learned(monkeypatch, tmp_path):
    """A model that has refused nothing yet: the learned file outlives a run, so a test must not read it."""
    from app.providers import openai_compat

    monkeypatch.setattr(openai_compat, "learned_path", lambda: tmp_path / "learned.json")
    monkeypatch.setattr(openai_compat.OpenAICompatibleClient, "_learned", {})
    monkeypatch.setattr(openai_compat.OpenAICompatibleClient, "_learned_loaded", True)


def test_a_plan_keeps_the_system_message_identical_while_the_shop_changes(monkeypatch, tmp_path):
    """The cached prefix must not move when a sale edits stock: the shop facts ride in the owner's message."""
    _fresh_learned(monkeypatch, tmp_path)

    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"tool": null, "arguments": {}, "reply": "ok"}'}}],
                "usage": {
                    "prompt_tokens": 15000,
                    "completion_tokens": 20,
                    "prompt_tokens_details": {"cached_tokens": 14800, "cache_write_tokens": 0},
                },
            },
        )

    provider, sent = _azure(monkeypatch, handler, deployment="cache-layout-test")
    shop = {"name": "Gupta Kirana", "products": [{"name": "cheeni", "stock_qty": 25}]}
    provider.plan(transcript="do kilo cheeni bech do", language="hi", tools=[], shop_context=shop, history=[])
    sold = {"name": "Gupta Kirana", "products": [{"name": "cheeni", "stock_qty": 23}]}
    provider.plan(transcript="haan", language="hi", tools=[], shop_context=sold, history=[])

    first, second = json.loads(sent[0].content), json.loads(sent[1].content)
    assert json.dumps(first["messages"][0]) == json.dumps(second["messages"][0])
    block = first["messages"][0]["content"]
    assert block[0]["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert first["prompt_cache_options"] == {"mode": "explicit", "ttl": "30m"}
    assert first["prompt_cache_key"] == first["prompt_cache_key"].strip()
    assert first["prompt_cache_key"].startswith("meghna:plan:hi:")
    user = first["messages"][-1]["content"]
    assert "SKILLS ACTIVE THIS TURN" in user and "do kilo cheeni bech do" in user
    assert '"stock_qty":25' in user and '"stock_qty":25' not in block
    assert "SKILLS ACTIVE THIS TURN" not in block, "the volatile block must not sit in the cached prefix"


def test_a_model_without_cache_breakpoints_still_gets_a_plan(monkeypatch, caplog, tmp_path):
    """gpt-oss-120b answers 400 for the cache fields; the owner's turn must not fail on them."""
    _fresh_learned(monkeypatch, tmp_path)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if "prompt_cache_options" in body:
            return httpx.Response(
                400, json={"error": {"message": "Unrecognized request argument supplied: prompt_cache_options"}}
            )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"tool": null, "arguments": {}, "reply": "ok"}'}}]}
        )

    provider, _ = _azure(monkeypatch, handler, deployment="no-breakpoint-test")
    with caplog.at_level("INFO"):
        plan = provider.plan(transcript="haan", language="hi", tools=[], shop_context={}, history=[])

    assert plan.reply == "ok"
    assert "prompt_cache_options" not in calls[-1] and "prompt_cache_key" not in calls[-1]
    assert isinstance(calls[-1]["messages"][0]["content"], str), "the prefix is sent as one plain system message"
    assert "cache breakpoints" in caplog.text


def test_cached_tokens_are_logged_so_the_hit_rate_is_visible(caplog):
    client = OpenAICompatibleClient(
        provider_name="azure", base_url="https://azure.test", api_key="k", model="gpt-6-luna"
    )
    body = {
        "usage": {
            "prompt_tokens": 16000,
            "completion_tokens": 30,
            "prompt_tokens_details": {"cached_tokens": 15893, "cache_write_tokens": 0},
        }
    }
    with caplog.at_level("INFO"):
        client._tokens(body)

    assert "15893 cached" in caplog.text and "99% reused" in caplog.text
