"""HTTP client for the SmartSpend API.

No Streamlit imports here, so it can be tested on its own. It keeps the access and refresh tokens,
refreshes an expired access token once and retries, and turns every failure into an `ApiError`
with a message that is safe to show to the user.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import httpx

DEFAULT_API_URL = os.getenv("API_URL", "http://localhost:8000")

# Tests replace this to talk to an in-process backend instead of the network.
HTTP_FACTORY: Callable[[], httpx.Client] | None = None


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def error_message(response: httpx.Response) -> str:
    """Turn an error response into one readable line (FastAPI sends a string or a list of problems)."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        parts = []
        for problem in detail:
            where = ".".join(str(p) for p in problem.get("loc", [])[1:])
            parts.append(f"{where}: {problem.get('msg', 'invalid')}" if where else str(problem.get("msg", "invalid")))
        return "; ".join(parts) or "Invalid request"
    return f"Request failed ({response.status_code})"


class ApiClient:
    def __init__(self, base_url: str | None = None, http: httpx.Client | None = None):
        if http is not None:
            self.http = http
        elif HTTP_FACTORY is not None:
            self.http = HTTP_FACTORY()
        else:
            self.http = httpx.Client(base_url=base_url or DEFAULT_API_URL, timeout=30)
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.user: dict[str, Any] | None = None

    @property
    def logged_in(self) -> bool:
        return self.access_token is not None and self.user is not None

    # ----- auth -----
    def login(self, email: str, password: str) -> None:
        response = self._send("POST", "/auth/login", data={"username": email, "password": password}, auth=False)
        if response.status_code != 200:
            raise ApiError(response.status_code, error_message(response))
        self._store_tokens(response.json())
        self.user = self.request("GET", "/auth/me")

    def register(self, email: str, password: str, full_name: str | None = None) -> None:
        payload = {"email": email, "password": password, "full_name": full_name or None}
        response = self._send("POST", "/auth/register", json=payload, auth=False)
        if response.status_code != 201:
            raise ApiError(response.status_code, error_message(response))
        self.login(email, password)

    def logout(self) -> None:
        self.access_token = self.refresh_token = self.user = None

    def _store_tokens(self, tokens: dict[str, str]) -> None:
        self.access_token = tokens["access_token"]
        self.refresh_token = tokens["refresh_token"]

    def _refresh(self) -> bool:
        if not self.refresh_token:
            return False
        response = self._send("POST", "/auth/refresh", json={"refresh_token": self.refresh_token}, auth=False)
        if response.status_code != 200:
            self.logout()
            return False
        self._store_tokens(response.json())
        return True

    # ----- requests -----
    def _send(self, method: str, path: str, *, auth: bool = True, **kwargs: Any) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.access_token}"} if auth and self.access_token else {}
        try:
            return self.http.request(method, path, headers=headers, **kwargs)
        except httpx.TransportError as exc:
            raise ApiError(0, f"Cannot reach the SmartSpend API ({type(exc).__name__}). Is it running?") from exc

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._send(method, path, **kwargs)
        if response.status_code == 401 and self._refresh():
            response = self._send(method, path, **kwargs)
        if response.status_code >= 400:
            raise ApiError(response.status_code, error_message(response))
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, json: Any = None, **params: Any) -> Any:
        return self.request("POST", path, json=json, params={k: v for k, v in params.items() if v is not None})

    def put(self, path: str, json: Any = None) -> Any:
        return self.request("PUT", path, json=json)

    def patch(self, path: str, json: Any = None) -> Any:
        return self.request("PATCH", path, json=json)

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    def upload(self, path: str, filename: str, content: bytes, data: dict[str, str] | None = None) -> Any:
        files = {"file": (filename, content, "text/csv")}
        return self.request("POST", path, files=files, data=data or {})
