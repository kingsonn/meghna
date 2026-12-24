"""Tests run against a real PostgreSQL database and the real FastAPI app (no mocks of the DB)."""

import os
from pathlib import Path

_test_database = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg2://postgres:postgres@localhost:5432/meghna_test",
)
# The app's own DATABASE_URL is often exported in a shell (the workspace does it for the preview).
# The suite must never seed that database: force the test database, or an explicit TEST_DATABASE_URL.
os.environ["DATABASE_URL"] = _test_database
os.environ.setdefault("DEMO_SHOP_SLUG", "meghna-kirana")
os.environ.setdefault("REASONING_PROVIDER", "mock")
os.environ.setdefault("SPEECH_PROVIDER", "mock")
# Pin vision to mock: with an Azure or Cerebras key exported, inference would otherwise auto-select
# that provider and the suite would call the network for every invoice test.
os.environ.setdefault("INFERENCE_PROVIDER", "mock")
# The API starts the Layer 3 worker thread; tests drive worker.tick themselves.
os.environ.setdefault("BACKOFFICE_WORKER", "false")
# Memory notes embed by default. Hashing is deterministic, offline and script-agnostic, so the suite
# exercises the real hybrid path (vector plus words) without downloading a model or calling a model.
os.environ.setdefault("EMBEDDING_PROVIDER", "hashing")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import SessionLocal, apply_schema  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import load_demo_data, reset_demo_data  # noqa: E402
from app.config import get_settings  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def prepare_database():
    apply_schema()
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        load_demo_data(db, slug)
    yield


@pytest.fixture(autouse=True)
def fresh_http_clients():
    """A kept-alive provider client outlives a test that patched the client class; drop it first."""
    from app.providers.http import forget_shared_clients

    forget_shared_clients()
    yield
    forget_shared_clients()


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def session_id(client) -> str:
    response = client.post("/api/sessions", params={"language": "hi"})
    assert response.status_code == 201, response.text
    return response.json()["session_id"]


@pytest.fixture(autouse=True)
def clean_sales():
    """Each test starts from the seeded history, with no sales added by an earlier test."""
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        load_demo_data(db, slug)
    yield


def turn(client, session_id, text, language="hi"):
    return client.post(f"/api/sessions/{session_id}/turn", data={"text": text, "language": language})


def shut_the_shop():
    """The catalogue and the shelf are closed-shop work: a test that edits them closes the counter."""
    from sqlalchemy import select

    from app.models import Shop

    with SessionLocal() as db:
        shop = db.execute(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).scalar_one()
        shop.is_open = False
        db.commit()
