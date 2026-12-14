"""Shared Streamlit helpers: the per-session API client and consistent error handling."""

from typing import Any

import streamlit as st

from api import ApiClient, ApiError


def get_api() -> ApiClient:
    if "api" not in st.session_state:
        st.session_state["api"] = ApiClient()
    return st.session_state["api"]


def require_login() -> ApiClient:
    """Every page starts with this: stop rendering unless someone is signed in."""
    api = get_api()
    if not api.logged_in:
        st.warning("Please sign in first.")
        st.stop()
    return api


def show_error(exc: ApiError) -> None:
    if exc.status == 401:  # the session expired and could not be refreshed
        get_api().logout()
        st.rerun()
    st.error(exc.message)


def call(func, *args: Any, default: Any = None, **kwargs: Any) -> Any:
    """Run an API call; on failure show the error and return `default`."""
    try:
        return func(*args, **kwargs)
    except ApiError as exc:
        show_error(exc)
        return default


def categories(api: ApiClient) -> list[dict]:
    return call(api.get, "/categories", default=[])


def category_options(cats: list[dict], type_: str | None = None) -> dict[str, int]:
    """Label -> id for a selectbox, optionally limited to one type."""
    return {c["name"]: c["id"] for c in cats if type_ is None or c["type"] == type_}
