"""Frontend tests run the real Streamlit pages against the real FastAPI backend (in-process, SQLite)."""

import os
import sys
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1]
BACKEND = FRONTEND.parent / "backend"
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-used-anywhere-else-1234567890")
for path in (str(FRONTEND), str(BACKEND)):
    if path not in sys.path:
        sys.path.insert(0, path)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import api as frontend_api  # noqa: E402
from app.database import get_db  # noqa: E402
from app.main import app as backend_app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture()
def backend():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _fk(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    backend_app.dependency_overrides[get_db] = lambda: (yield session)
    with TestClient(backend_app) as client:
        yield client
    backend_app.dependency_overrides.clear()
    session.close()
    engine.dispose()


@pytest.fixture()
def logged_in(backend, monkeypatch):
    """An ApiClient already signed in as a fresh user, talking to the in-process backend."""
    monkeypatch.setattr(frontend_api, "HTTP_FACTORY", lambda: backend)
    client = frontend_api.ApiClient()
    client.register("asha@example.com", "correct-horse-1", "Asha")
    return client
