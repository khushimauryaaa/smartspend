"""Password hashing and JWT helpers."""

from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.config import get_settings

ACCESS = "access"
REFRESH = "refresh"

_hasher = PasswordHasher()

# Verified against when a login email does not exist, so the response time does not
# reveal which emails are registered.
DUMMY_HASH = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_token(user_id: int, token_type: str, expires_in: timedelta) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "type": token_type, "iat": now, "exp": now + expires_in}
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def decode_token(token: str, expected_type: str) -> int | None:
    """Return the user id inside a valid token of the expected type, otherwise None."""
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != expected_type:
        return None
    try:
        return int(payload["sub"])
    except (KeyError, ValueError, TypeError):
        return None


def create_token_pair(user_id: int) -> dict[str, str]:
    settings = get_settings()
    return {
        "access_token": create_token(user_id, ACCESS, timedelta(minutes=settings.access_token_expire_minutes)),
        "refresh_token": create_token(user_id, REFRESH, timedelta(days=settings.refresh_token_expire_days)),
        "token_type": "bearer",
    }
