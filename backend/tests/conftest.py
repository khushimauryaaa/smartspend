import os
from collections.abc import Callable, Generator

# Must be set before the app is imported (settings are read once). A long key avoids
# PyJWT's short-key warning; the real secret is never used in tests.
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-used-anywhere-else-1234567890")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import get_db
from app.main import app
from app.models import Base

PASSWORD = "correct-horse-1"


@pytest.fixture()
def engine():
    """Fresh in-memory SQLite database per test, with foreign keys enforced."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db(engine) -> Generator[Session, None, None]:
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def register_user(client: TestClient) -> Callable[..., dict[str, str]]:
    """Register and log in a user; returns the Authorization headers for that user."""

    def _register(email: str = "asha@example.com", password: str = PASSWORD, full_name: str = "Asha") -> dict[str, str]:
        response = client.post("/auth/register", json={"email": email, "password": password, "full_name": full_name})
        assert response.status_code == 201, response.text
        login = client.post("/auth/login", data={"username": email, "password": password})
        assert login.status_code == 200, login.text
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    return _register


@pytest.fixture()
def headers(register_user) -> dict[str, str]:
    """Auth headers for a default test user."""
    return register_user()


@pytest.fixture()
def other_headers(register_user) -> dict[str, str]:
    """Auth headers for a second user, used to prove users cannot see each other's data."""
    return register_user("ravi@example.com", full_name="Ravi")


@pytest.fixture()
def category_ids(client: TestClient, headers) -> Callable[[str, str], int]:
    """Look up a default category id for the default test user by name and type."""

    def _find(name: str, type_: str = "expense") -> int:
        categories = client.get("/categories", headers=headers).json()
        return next(c["id"] for c in categories if c["name"] == name and c["type"] == type_)

    return _find
