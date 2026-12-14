"""Monthly budgets with progress bars."""

import datetime as dt
from decimal import Decimal

import streamlit as st

from formatting import format_money, month_label, recent_months
from ui import call, categories, category_options, require_login

api = require_login()
st.title("Budgets")

month = st.selectbox("Month", recent_months(dt.date.today(), 12), format_func=month_label, key="budget_month")
budgets = call(api.get, "/budgets", month=month.isoformat(), default=[])

if not budgets:
    st.info(f"No budgets set for {month_label(month)}. Add one below.")
for budget in budgets:
    left, right = st.columns([6, 1])
    with left:
        percent = budget["percent_used"]
        status = "🚨 over budget" if budget["over_budget"] else ("⚠️ close to the limit" if percent >= 80 else "")
        st.write(f"**{budget['category_name']}**: {format_money(budget['spent'])} of {format_money(budget['limit_amount'])} · {percent:.0f}% {status}")
        st.progress(min(percent / 100, 1.0))
        if not budget["over_budget"]:
            st.caption(f"{format_money(budget['remaining'])} left")
    if right.button("Remove", key=f"rm_budget_{budget['id']}"):
        call(api.delete, f"/budgets/{budget['id']}")
        st.rerun()

st.divider()
st.subheader("Set a budget")
options = category_options(categories(api), "expense")
with st.form("set_budget"):
    category = st.selectbox("Category", list(options))
    limit = st.number_input("Monthly limit", min_value=1.0, value=5000.0, step=500.0, format="%.2f")
    st.caption(f"For {month_label(month)}. Setting a budget again for the same category updates it.")
    if st.form_submit_button("Save budget", type="primary"):
        body = {"category_id": options[category], "month": month.isoformat(), "limit_amount": f"{Decimal(str(limit)):.2f}"}
        if call(api.put, "/budgets", json=body) is not None:
            st.toast("Budget saved", icon="✅")
            st.rerun()
