from datetime import timedelta

from sqlalchemy import select

from app.models import User
from app.security import ACCESS, REFRESH, create_token
from tests.conftest import PASSWORD


def test_register_returns_user_without_password(client):
    response = client.post(
        "/auth/register", json={"email": "Asha@Example.com", "password": PASSWORD, "full_name": "Asha"}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "asha@example.com"  # normalized to lower case
    assert body["full_name"] == "Asha"
    assert "password" not in body and "password_hash" not in body


def test_password_is_stored_hashed(client, db):
    client.post("/auth/register", json={"email": "asha@example.com", "password": PASSWORD})
    user = db.scalar(select(User))
    assert user.password_hash != PASSWORD
    assert user.password_hash.startswith("$argon2")


def test_register_seeds_default_categories(client, headers):
    categories = client.get("/categories", headers=headers).json()
    names = {(c["name"], c["type"]) for c in categories}
    assert ("Food & Dining", "expense") in names
    assert ("Salary", "income") in names


def test_register_duplicate_email_is_rejected_case_insensitively(client):
    client.post("/auth/register", json={"email": "asha@example.com", "password": PASSWORD})
    response = client.post("/auth/register", json={"email": "ASHA@example.com", "password": PASSWORD})
    assert response.status_code == 409


def test_register_validates_input(client):
    assert client.post("/auth/register", json={"email": "not-an-email", "password": PASSWORD}).status_code == 422
    assert client.post("/auth/register", json={"email": "a@example.com", "password": "short"}).status_code == 422


def test_login_returns_tokens(client):
    client.post("/auth/register", json={"email": "asha@example.com", "password": PASSWORD})
    response = client.post("/auth/login", data={"username": "asha@example.com", "password": PASSWORD})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"] and body["refresh_token"]


def test_login_rejects_wrong_password_and_unknown_email(client):
    client.post("/auth/register", json={"email": "asha@example.com", "password": PASSWORD})
    wrong = client.post("/auth/login", data={"username": "asha@example.com", "password": "wrong-password"})
    unknown = client.post("/auth/login", data={"username": "nobody@example.com", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()  # the message does not reveal which emails exist


def test_me_requires_a_token(client):
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_me_returns_current_user(client, headers):
    body = client.get("/auth/me", headers=headers).json()
    assert body["email"] == "asha@example.com"


def test_refresh_issues_working_tokens(client):
    client.post("/auth/register", json={"email": "asha@example.com", "password": PASSWORD})
    tokens = client.post("/auth/login", data={"username": "asha@example.com", "password": PASSWORD}).json()

    response = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 200
    new_access = response.json()["access_token"]
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {new_access}"}).status_code == 200


def test_token_types_cannot_be_swapped(client):
    client.post("/auth/register", json={"email": "asha@example.com", "password": PASSWORD})
    tokens = client.post("/auth/login", data={"username": "asha@example.com", "password": PASSWORD}).json()

    # An access token is not a refresh token, and a refresh token cannot call the API.
    assert client.post("/auth/refresh", json={"refresh_token": tokens["access_token"]}).status_code == 401
    refresh_as_bearer = {"Authorization": f"Bearer {tokens['refresh_token']}"}
    assert client.get("/auth/me", headers=refresh_as_bearer).status_code == 401


def test_expired_token_is_rejected(client, headers):
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    expired = create_token(user_id, ACCESS, timedelta(seconds=-5))
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    expired_refresh = create_token(user_id, REFRESH, timedelta(seconds=-5))
    assert client.post("/auth/refresh", json={"refresh_token": expired_refresh}).status_code == 401


def test_token_for_deleted_user_is_rejected(client, db, headers):
    db.delete(db.scalar(select(User)))
    db.commit()
    assert client.get("/auth/me", headers=headers).status_code == 401
