"""FastAPI application entrypoint: configures logging, providers, schema and routes."""

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import routes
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    routes.providers = build_providers(settings)
    routes.sessions = SessionStore(ttl_minutes=settings.session_ttl_minutes, max_history=settings.max_turn_history)
    routes.orchestrator = Orchestrator(reasoning=routes.providers.reasoning, settings=settings)
    try:
        apply_schema()
    except Exception:
        logger.exception("could not apply schema; run `python -m app.seed` once PostgreSQL is reachable")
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


@app.middleware("http")
async def bind_device(request: Request, call_next):
    """One browser, one shop: hand the request's device id to current_shop and clear it after."""
    device_id = request.headers.get("X-Device-Id") or None
    token = routes.DEVICE_ID.set(device_id)
    try:
        return await call_next(request)
    finally:
        routes.DEVICE_ID.reset(token)


@app.exception_handler(MeghnaError)
async def meghna_error_handler(request: Request, exc: MeghnaError) -> JSONResponse:
    logger.warning("handled error %s on %s: %s", exc.code, request.url.path, exc.message)
    return JSONResponse(status_code=400, content={"detail": exc.message, "code": exc.code})


WEB_DIST = Path(__file__).resolve().parents[1] / "dist"


class SpaFiles(StaticFiles):
    """The built SPA, so one container can serve the app and its API on one origin."""

    async def get_response(self, path: str, scope):
        if not (Path(self.directory) / path).is_file():
            path = "index.html"
        return await super().get_response(path, scope)


if WEB_DIST.is_dir():
    app.mount("/", SpaFiles(directory=str(WEB_DIST), html=True), name="web")
