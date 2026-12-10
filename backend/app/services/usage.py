"""Model usage ledger: the rows behind routing budgets, credit spend and the Models panel."""

import logging
from datetime import datetime, time, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ModelUsage

logger = logging.getLogger(__name__)


def record(
    db: Session,
    *,
    provider: str,
    model: str,
    task: str,
    tokens_in: int,
    tokens_out: int,
    credits: int,
    latency_ms: int,
    ok: bool,
    error_code: str | None = None,
    shop_id: int | None = None,
) -> ModelUsage | None:
    def row(shop: int | None) -> ModelUsage:
        return ModelUsage(
            provider=provider,
            model=model,
            task=task,
            tokens_in=max(0, tokens_in),
            tokens_out=max(0, tokens_out),
            credits=max(0, credits),
            latency_ms=max(0, latency_ms),
            ok=ok,
            error_code=error_code,
            shop_id=shop,
        )

    for link in ((shop_id, None) if shop_id is not None else (None,)):
        usage = row(link)
        try:
            with db.begin_nested():
                db.add(usage)
            db.commit()
            return usage
        except IntegrityError:
            # A shop deleted under a live session — a reset, a closed account — must not take the
            # turn down with it. The row is metrics; the shop link is the only optional part.
            logger.warning("usage row for shop %s has no shop to point at; recording it unlinked", link)
    return None


def _since_midnight() -> datetime:
    now = datetime.now(timezone.utc)
    return datetime.combine(now.date(), time.min, tzinfo=timezone.utc)


def today_totals(db: Session) -> dict[tuple[str, str], dict]:
    rows = db.execute(
        select(
            ModelUsage.provider,
            ModelUsage.model,
            func.count(ModelUsage.id).label("calls"),
            func.coalesce(func.sum(ModelUsage.tokens_in), 0).label("tokens_in"),
            func.coalesce(func.sum(ModelUsage.tokens_out), 0).label("tokens_out"),
            func.coalesce(func.sum(ModelUsage.credits), 0).label("credits"),
            func.coalesce(func.avg(ModelUsage.latency_ms), 0).label("latency"),
            func.count().filter(ModelUsage.ok.is_(False)).label("failures"),
        )
        .where(ModelUsage.created_at >= _since_midnight())
        .group_by(ModelUsage.provider, ModelUsage.model)
    )
    totals = {}
    for row in rows:
        totals[(row.provider, row.model)] = {
            "calls": int(row.calls or 0),
            "tokens_in": int(row.tokens_in or 0),
            "tokens_out": int(row.tokens_out or 0),
            "credits": int(row.credits or 0),
            "avg_latency_ms": int(row.latency or 0),
            "failures": int(row.failures or 0),
        }
    return totals


def recent(db: Session, *, limit: int = 14) -> list[ModelUsage]:
    return list(db.scalars(select(ModelUsage).order_by(ModelUsage.created_at.desc()).limit(limit)))


def estimate_credits(tokens_in: int, tokens_out: int, weight: float) -> int:
    """Credits in hundredths: 1 credit = 1,000 tokens, weighted by the model's free-tier cost."""
    return int(round((tokens_in + tokens_out) / 1000 * weight * 100))
