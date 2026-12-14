"""Sign in / create account screen."""

import streamlit as st

from api import ApiError
from ui import get_api


def show_auth() -> None:
    api = get_api()
    left, middle, right = st.columns([1, 2, 1])
    with middle:
        st.title("💸 SmartSpend")
        st.caption("Track spending, import bank statements, and see where your money goes.")
        sign_in, sign_up = st.tabs(["Sign in", "Create account"])

        with sign_in, st.form("login_form"):
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")
            if st.form_submit_button("Sign in", type="primary", width="stretch"):
                try:
                    api.login(email.strip(), password)
                    st.rerun()
                except ApiError as exc:
                    st.error(exc.message)

        with sign_up, st.form("register_form"):
            name = st.text_input("Name (optional)", key="register_name")
            email = st.text_input("Email", key="register_email")
            password = st.text_input("Password (at least 8 characters)", type="password", key="register_password")
            if st.form_submit_button("Create account", type="primary", width="stretch"):
                try:
                    api.register(email.strip(), password, name.strip() or None)
                    st.rerun()
                except ApiError as exc:
                    st.error(exc.message)
