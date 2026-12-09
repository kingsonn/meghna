"""FastAPI application entrypoint: configures logging, providers, schema and routes."""

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import dbcheck
from app.api import auth, routes
from app.backoffice import worker as backoffice
from app.config import get_settings
from app.db import apply_schema
from app.orchestrator.orchestrator import Orchestrator
from app.orchestrator.session_manager import SessionStore
from app.providers.registry import build_providers
from app.services.errors import MeghnaError

logger = logging.getLogger("app")


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def _warm_hot_lines(settings) -> None:
    """Synthesize the standing lines once per boot, so a short reply never waits for a TTS call."""
    from app.db import SessionLocal
    from app.services import reply_templates

    db = SessionLocal()
    try:
        if settings.sarvam_api_key:
            made = reply_templates.warm(db, settings)
            if made:
                logger.info("voice templates: synthesized %s hot lines", made)
        reply_templates.load_cache(db)
    except Exception:  # noqa: BLE001 - a cold cache is slow, not broken
        logger.exception("could not pre-synthesize the hot lines")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    routes.providers = build_providers(settings)
    routes.sessions = SessionStore(ttl_minutes=settings.session_ttl_minutes, max_history=settings.max_turn_history)
    routes.orchestrator = Orchestrator(reasoning=routes.providers.reasoning, settings=settings)
    try:
        dbcheck.wait()
        apply_schema()
    except dbcheck.DatabaseUnavailable as exc:
        logger.error("%s", exc)
        raise
    except Exception as exc:  # noqa: BLE001 - a schema that cannot apply is never a working API
        logger.error(
            "could not apply the schema at %s: %s\n  fix: %s",
            dbcheck.target(settings.database_url),
            dbcheck.first_line(exc),
            dbcheck.hint(exc),
        )
        raise
    threading.Thread(target=_warm_hot_lines, args=(settings,), name="voice-templates", daemon=True).start()
    stop_backoffice = threading.Event()
    backoffice_thread = None
    if settings.backoffice_worker:
        backoffice_thread = threading.Thread(
            target=backoffice.run_forever,
            args=(stop_backoffice,),
            name="backoffice",
            daemon=True,
        )
        backoffice_thread.start()
    logger.info("Meghna API ready (reasoning=%s speech=%s)", routes.providers.reasoning.name, routes.providers.speech.name)
    try:
        yield
    finally:
        if backoffice_thread is not None:
            stop_backoffice.set()
            backoffice_thread.join(timeout=5.0)


settings = get_settings()
app = FastAPI(title="Meghna API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.include_router(routes.router, prefix="/api")
app.include_router(auth.router, prefix="/api")


@app.middleware("http")
async def bind_identity(request: Request, call_next):
    """Hand the request's device id and session cookie to current_shop, then clear them.

    Neither is trusted here: `current_shop` checks the cookie against `auth_sessions` and the
    device against the row a login wrote.
    """
    device_id = request.headers.get("X-Device-Id") or None
    device_token = routes.DEVICE_ID.set(device_id)
    session_token = routes.SESSION_TOKEN.set(request.cookies.get(auth.COOKIE_NAME))
    try:
        return await call_next(request)
    finally:
        routes.DEVICE_ID.reset(device_token)
        routes.SESSION_TOKEN.reset(session_token)


@app.exception_handler(MeghnaError)
async def meghna_error_handler(request: Request, exc: MeghnaError) -> JSONResponse:
    logger.warning("handled error %s on %s: %s", exc.code, request.url.path, exc.message)
    return JSONResponse(status_code=400, content={"detail": exc.message, "code": exc.code})
