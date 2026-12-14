"""SmartSpend: Streamlit frontend. Run with `streamlit run app.py`."""

import streamlit as st

from auth_page import show_auth
from ui import get_api

st.set_page_config(page_title="SmartSpend", page_icon="💸", layout="wide")

api = get_api()
if not api.logged_in:
    show_auth()
    st.stop()

pages = [
    st.Page("views/dashboard.py", title="Dashboard", icon=":material/dashboard:", default=True),
    st.Page("views/transactions.py", title="Transactions", icon=":material/receipt_long:"),
    st.Page("views/import_page.py", title="Import statement", icon=":material/upload_file:"),
    st.Page("views/budgets.py", title="Budgets", icon=":material/savings:"),
    st.Page("views/settings.py", title="Categories & rules", icon=":material/tune:"),
]
navigation = st.navigation(pages)

with st.sidebar:
    st.markdown(f"**{api.user.get('full_name') or api.user['email']}**")
    st.caption(api.user["email"])
    if st.button("Sign out", icon=":material/logout:", width="stretch"):
        api.logout()
        st.rerun()

navigation.run()
