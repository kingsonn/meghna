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
from app.providers import azure
from app.providers.base import HistoryTurn, Plan, ToolDoc
from app.providers.openai_compat import OpenAICompatibleReasoningProvider
from app.providers.prompt import build_system_prompt
from app.providers.registry import cerebras_reasoning
from app.routing.catalog import (
    MODELS,
    TASK_LABELS,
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
# When a model first tripped its budget this UTC day, so /api/routing can say "exhausted since".
_exhausted_since: dict[str, datetime] = {}


def _provider_for(spec: ModelSpec, settings: Settings):
    if spec.key in _provider_cache:
        return _provider_cache[spec.key]
    provider: object
    if spec.provider == "azure":
        provider = azure.reasoning(settings)
    elif spec.provider == "cerebras":
        provider = cerebras_reasoning(settings)
    else:  # pragma: no cover - catalogue is closed
        raise ValueError(spec.provider)
    _provider_cache[spec.key] = provider
    return provider


def reset_state() -> None:
    """Tests use this so a cooldown from one case never leaks into the next."""
    _cooldown.clear()
    _provider_cache.clear()
    _exhausted_since.clear()
    cache.provider_spend.clear()


def _today_totals(db: Session) -> dict[tuple[str, str], dict]:
    """Today's spend per provider/model. One minute old is close enough for a budget gate."""
    return cache.provider_spend.read("totals", lambda: usage_service.today_totals(db))


def _over_budget(spec: ModelSpec, used: dict) -> str | None:
    """Why a model may not answer right now, or None while it still has room."""
    calls = used.get("calls", 0)
    tokens = used.get("tokens_in", 0) + used.get("tokens_out", 0)
    credits = used.get("credits", 0)  # credits stored x100 internally
    if calls >= spec.calls_per_day:
        return f"call budget {calls}/{spec.calls_per_day}"
    if tokens >= spec.tokens_per_day:
        return f"token budget {tokens:,}/{spec.tokens_per_day:,}"
    if credits >= spec.credit_budget * 100:
        return f"credit budget {credits // 100}/{spec.credit_budget}"
    return None


def available(db: Session, task: str, settings: Settings | None = None) -> list[ModelSpec]:
    """Candidates for a task that have a key, budget left and no active cooldown, in priority order."""
    settings = settings or get_settings()
    totals = _today_totals(db)
    now = datetime.now(timezone.utc)
    picked = []
    for spec in candidates(task, settings):
        if not provider_key_configured(settings, spec.provider):
            continue
        if _cooldown.get(spec.key, now - timedelta(seconds=1)) > now:
            continue
        reason = _over_budget(spec, totals.get((spec.provider, spec.model), {}))
        if reason:
            # The silent drop that once made "out of budget" look like Azure being broken: say why
            # in the log and remember when it tripped for the Models panel.
            _exhausted_since.setdefault(spec.key, now)
            logger.warning("%s: skipped, over %s", spec.key, reason)
            continue
        _exhausted_since.pop(spec.key, None)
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
        active_skills: list[str] | None = None,
    ) -> Plan:
        task = task_for_transcript(transcript)
        effort = self.settings.effort_for(task)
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
            prompt = build_system_prompt(
                language=language, tools=tools, shop_context=shop_context, active_skills=active_skills
            )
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
                    plan = _run_with_deadline(
                        provider,
                        budget,
                        transcript,
                        language,
                        tools,
                        shop_context,
                        history,
                        active_skills,
                        effort,
                    )
                    if not plan.tool and not plan.steps and not (plan.reply or "").strip():
                        # An answer with nothing in it is a failed answer, not a plan: the owner
                        # would hear "I did not catch that" after a model that did answer. The next
                        # model gets the turn, the same as a timeout.
                        raise ProviderError("answered with no tool and no words")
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
                # The API reports what it really counted; the len//4 figures are only the fallback
                # for a provider that sent no usage block.
                reported = getattr(provider, "last_usage", None) or ()
                if reported and reported[0]:
                    tokens_in = int(reported[0])
                if len(reported) > 1 and reported[1]:
                    tokens_out = int(reported[1])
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
    provider,
    budget: float,
    transcript: str,
    language: Language,
    tools: list[ToolDoc],
    shop_context: dict,
    history: list[HistoryTurn],
    active_skills: list[str] | None = None,
    reasoning_effort: str | None = None,
) -> Plan:
    """Call the provider, but stop waiting on it once `budget` seconds are gone.

    The abandoned thread finishes on its own; the httpx timeout is set to the same budget so it
    cannot outlive the turn by much.
    """
    call = {
        "transcript": transcript,
        "language": language,
        "tools": tools,
        "shop_context": shop_context,
        "history": history,
        "active_skills": active_skills,
    }
    if isinstance(provider, OpenAICompatibleReasoningProvider):
        # A "haan" or a greeting does not need the planner's thinking; only the plan task pays for it.
        call["reasoning_effort"] = reasoning_effort
    future = _PLAN_POOL.submit(provider.plan, **call)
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


def _mode(settings: Settings) -> str:
    """`mock` when the shop is genuinely offline, `live` when a real provider will answer."""
    if settings.reasoning_provider.lower() == "mock":
        return "mock"
    return "live" if any(provider_key_configured(settings, name) for name in ("azure", "cerebras")) else "mock"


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
        elif _over_budget(spec, used):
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
                exhausted_since=_exhausted_since.get(spec.key) if status == "exhausted" else None,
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
            exhausted_since=None,
        ),
    )
    rules = [
        RoutingRuleOut(task=TASK_LABELS[task], label=label, order=[spec.label for spec in candidates(task, settings)])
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
        mode=_mode(settings),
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
