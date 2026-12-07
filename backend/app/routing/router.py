"""The router itself: budget-aware selection, fallback, and the report behind /api/routing."""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import datetime, time as clock, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app import cache
from app.config import Settings, get_settings
from app.db import SessionLocal, current_session, session_scope
from app.providers.base import HistoryTurn, Plan, ToolDoc
from app.providers.gemini import GeminiReasoningProvider
from app.providers.openai_compat import OpenAICompatibleReasoningProvider
from app.providers.prompt import build_system_prompt
from app.routing.catalog import (
    MODELS,
    MODELS_BY_KEY,
    TASK_LABELS,
    TASK_ORDER,
    TASK_RULES,
    ModelSpec,
    candidates,
    provider_key_configured,
    task_for_transcript,
)
from app.schemas import Language, RoutingCallOut, RoutingModelOut, RoutingResponse, RoutingRuleOut
from app.services import usage as usage_service
from app.services.errors import ProviderError, RoutingUnavailable

logger = logging.getLogger(__name__)

# Long enough for one plan per connection, short enough that an abandoned hung call cannot pile up.
_PLAN_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="plan")

COOLDOWN_SECONDS = 45
_cooldown: dict[str, datetime] = {}
_provider_cache: dict[str, object] = {}


def _provider_for(spec: ModelSpec, settings: Settings):
    if spec.key in _provider_cache:
        return _provider_cache[spec.key]
    provider: object
    if spec.provider == "gemini":
        provider = GeminiReasoningProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_text_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    elif spec.provider == "groq":
        provider = OpenAICompatibleReasoningProvider(
            provider_name="groq",
            base_url="https://api.groq.com/openai/v1",
            api_key=settings.groq_api_key,
            model=settings.groq_text_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    elif spec.provider == "cerebras":
        provider = OpenAICompatibleReasoningProvider(
            provider_name="cerebras",
            base_url="https://api.cerebras.ai/v1",
            api_key=settings.cerebras_api_key,
            model=settings.cerebras_text_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    else:  # pragma: no cover - catalogue is closed
        raise ValueError(spec.provider)
    _provider_cache[spec.key] = provider
    return provider


def reset_state() -> None:
    """Tests use this so a cooldown from one case never leaks into the next."""
    _cooldown.clear()
    _provider_cache.clear()
    cache.provider_spend.clear()


def _today_totals(db: Session) -> dict[tuple[str, str], dict]:
    """Today's spend per provider/model. One minute old is close enough for a budget gate."""
    return cache.provider_spend.read("totals", lambda: usage_service.today_totals(db))


def available(db: Session, task: str, settings: Settings | None = None) -> list[ModelSpec]:
    """Candidates for a task that have a key, budget left and no active cooldown, in priority order."""
    settings = settings or get_settings()
    totals = _today_totals(db)
    now = datetime.now(timezone.utc)
    picked = []
    for spec in candidates(task):
        if not provider_key_configured(settings, spec.provider):
            continue
        if _cooldown.get(spec.key, now - timedelta(seconds=1)) > now:
            continue
        used = totals.get((spec.provider, spec.model), {})
        if used.get("calls", 0) >= spec.calls_per_day:
            continue
        if used.get("tokens_in", 0) + used.get("tokens_out", 0) >= spec.tokens_per_day:
            continue
        if used.get("credits", 0) >= spec.credit_budget * 100:  # credits stored x100 internally
            continue
        picked.append(spec)
    return picked


def _estimate_tokens(system_prompt: str, transcript: str, history: list[HistoryTurn]) -> int:
    text = system_prompt + transcript + "".join(turn.text for turn in history)
    return max(24, len(text) // 4)


class RoutedReasoningProvider:
    """A ReasoningProvider that asks the router for a model per turn and fails over transparently."""

    name = "routed"

    def __init__(self, settings: Settings | None = None, db_factory=SessionLocal) -> None:
        self.settings = settings or get_settings()
        self._db_factory = db_factory
        # Filled on every plan call so the UI can say which model answered and who failed first.
        self.last: dict[str, Any] | None = None

    def plan(
        self,
        *,
        transcript: str,
        language: Language,
        tools: list[ToolDoc],
        shop_context: dict,
        history: list[HistoryTurn],
    ) -> Plan:
        task = task_for_transcript(transcript)
        db = current_session()
        owned = db is None
        if owned:
            db = self._db_factory()
        errors: list[str] = []
        # One wall clock for every model in this turn. Each attempt gets what is left of it, so a
        # provider that hangs cannot eat the whole budget and the fallback still gets a turn.
        deadline = time.monotonic() + self.settings.plan_deadline_seconds
        try:
            order = available(db, task, self.settings)
            if not order:
                raise RoutingUnavailable("No free-tier model has budget left right now")
            prompt = build_system_prompt(language=language, tools=tools, shop_context=shop_context)
            tokens_in = _estimate_tokens(prompt, transcript, history)
            for spec in order:
                remaining = deadline - time.monotonic()
                if remaining <= 0.05:
                    errors.append(f"{spec.key}: skipped, plan deadline reached")
                    break
                budget = min(self.settings.provider_timeout_seconds, remaining)
                provider = _provider_for(spec, self.settings)
                started = time.monotonic()
                try:
                    plan = _run_with_deadline(provider, budget, transcript, language, tools, shop_context, history)
                except ProviderError as exc:
                    latency = int((time.monotonic() - started) * 1000)
                    _cooldown[spec.key] = datetime.now(timezone.utc) + timedelta(seconds=COOLDOWN_SECONDS)
                    errors.append(f"{spec.key}: {exc}")
                    usage_service.record(
                        db,
                        provider=spec.provider,
                        model=spec.model,
                        task=task,
                        tokens_in=tokens_in,
                        tokens_out=0,
                        credits=usage_service.estimate_credits(tokens_in, 0, spec.weight),
                        latency_ms=latency,
                        ok=False,
                        error_code=getattr(exc, "code", "provider_error"),
                        shop_id=shop_context.get("shop_id"),
                    )
                    logger.warning("%s failed in %sms (%s), trying the next model", spec.key, latency, exc)
                    continue
                latency = int((time.monotonic() - started) * 1000)
                tokens_out = max(8, len(json.dumps(plan.model_dump(mode="json"))) // 4)
                usage_service.record(
                    db,
                    provider=spec.provider,
                    model=spec.model,
                    task=task,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    credits=usage_service.estimate_credits(tokens_in, tokens_out, spec.weight),
                    latency_ms=latency,
                    ok=True,
                    shop_id=shop_context.get("shop_id"),
                )
                logger.info("routed %s -> %s (%sms)", task, spec.key, latency)
                self.last = {
                    "task": task,
                    "provider": spec.provider,
                    "model": spec.model,
                    "latency_ms": latency,
                    "fallbacks": errors,
                }
                return plan
            self.last = {"task": task, "provider": None, "model": None, "latency_ms": None, "fallbacks": errors}
            raise ProviderError("; ".join(errors) or "every model failed")
        finally:
            if owned:
                db.close()


def _run_with_deadline(
    provider, budget: float, transcript: str, language: Language, tools: list[ToolDoc], shop_context: dict, history: list[HistoryTurn]
) -> Plan:
    """Call the provider, but stop waiting on it once `budget` seconds are gone.

    The abandoned thread finishes on its own; the httpx timeout is set to the same budget so it
    cannot outlive the turn by much.
    """
    future = _PLAN_POOL.submit(
        provider.plan,
        transcript=transcript,
        language=language,
        tools=tools,
        shop_context=shop_context,
        history=history,
    )
    try:
        return future.result(timeout=budget)
    except FuturesTimeout as exc:
        future.cancel()
        raise ProviderError(f"no answer within {budget:.1f}s") from exc


def record_local_call(db: Session, *, provider: str, model: str, task: str, tokens_in: int, tokens_out: int, latency_ms: int, ok: bool, error_code: str | None = None, shop_id: int | None = None) -> None:
    """Single-provider and mock turns still write a row so the Models panel shows real numbers."""
    usage_service.record(
        db,
        provider=provider,
        model=model,
        task=task,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        credits=0,
        latency_ms=latency_ms,
        ok=ok,
        error_code=error_code,
        shop_id=shop_id,
    )


def report(db: Session, settings: Settings | None = None) -> RoutingResponse:
    settings = settings or get_settings()
    totals = _today_totals(db)
    now = datetime.now(timezone.utc)
    models: list[RoutingModelOut] = []
    for spec in MODELS:
        used = totals.get((spec.provider, spec.model), {})
        configured = provider_key_configured(settings, spec.provider)
        cooling = _cooldown.get(spec.key, now - timedelta(seconds=1)) > now
        calls = used.get("calls", 0)
        tokens = used.get("tokens_in", 0) + used.get("tokens_out", 0)
        credits = used.get("credits", 0) / 100
        if not configured:
            status = "key_missing"
        elif cooling:
            status = "cooling"
        elif calls >= spec.calls_per_day or tokens >= spec.tokens_per_day or credits >= spec.credit_budget:
            status = "exhausted"
        elif calls == 0:
            status = "idle"
        else:
            status = "healthy"
        models.append(
            RoutingModelOut(
                provider=spec.provider,
                model=spec.model,
                label=spec.label,
                tasks=[TASK_LABELS[task] for task in spec.tasks],
                configured=configured,
                weight=spec.weight,
                calls_used=calls,
                call_limit=spec.calls_per_day,
                tokens_used=tokens,
                token_limit=spec.tokens_per_day,
                credits_used=round(credits, 1),
                credit_budget=spec.credit_budget,
                avg_latency_ms=used.get("avg_latency_ms", 0) or spec.typical_latency_ms,
                failures=used.get("failures", 0),
                status=status,
            )
        )
    local = totals.get(("mock", "local"), {})
    models.insert(
        0,
        RoutingModelOut(
            provider="mock",
            model="local",
            label="Local mock (offline)",
            tasks=["Plan", "Quick"],
            configured=True,
            weight=0.0,
            calls_used=local.get("calls", 0),
            call_limit=0,
            tokens_used=local.get("tokens_in", 0) + local.get("tokens_out", 0),
            token_limit=0,
            credits_used=0,
            credit_budget=0,
            avg_latency_ms=local.get("avg_latency_ms", 0) or 12,
            failures=local.get("failures", 0),
            status="healthy" if local.get("calls") else "idle",
        ),
    )
    rules = [
        RoutingRuleOut(task=TASK_LABELS[task], label=label, order=[MODELS_BY_KEY[key].label for key in TASK_ORDER[task]])
        for task, label, _ in TASK_RULES
    ]
    recent = [
        RoutingCallOut(
            provider=row.provider,
            model=row.model,
            task=row.task,
            tokens_in=row.tokens_in,
            tokens_out=row.tokens_out,
            credits=row.credits / 100,
            latency_ms=row.latency_ms,
            ok=row.ok,
            error_code=row.error_code,
            created_at=row.created_at,
        )
        for row in usage_service.recent(db, limit=14)
    ]
    calls_today = sum(row.get("calls", 0) for row in totals.values())
    credits_today = sum(row.get("credits", 0) for row in totals.values()) / 100
    live_models = [m for m in models if m.provider != "mock"]
    configured_latencies = [m.avg_latency_ms for m in live_models if m.configured]
    baseline = max(configured_latencies, default=0) * calls_today
    actual = sum(row.get("avg_latency_ms", 0) * row.get("calls", 0) for row in totals.values())
    resets = datetime.combine((now + timedelta(days=1)).date(), clock.min, tzinfo=timezone.utc)
    return RoutingResponse(
        mode="live" if settings.reasoning_provider.lower() in ("auto", "routed") else "mock",
        strategy="Task-aware free-tier routing: quality for plans, latency for confirmations, Gemini for photos, with automatic failover and per-model daily caps.",
        resets_at=resets,
        models=models,
        rules=rules,
        recent_calls=recent,
        calls_today=calls_today,
        credits_today=round(credits_today, 1),
        credit_budget=sum(spec.credit_budget for spec in MODELS),
        saved_ms_vs_baseline=max(0, int(baseline - actual)),
    )
