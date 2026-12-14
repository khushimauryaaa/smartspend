"""Transactions: browse, search, add, edit and delete."""

import datetime as dt
from decimal import Decimal

import pandas as pd
import streamlit as st

from formatting import format_money
from ui import call, categories, category_options, require_login

api = require_login()
st.title("Transactions")

cats = categories(api)
names_by_id = {c["id"]: c["name"] for c in cats}

# ----- add -----
with st.expander("Add a transaction", icon=":material/add:"):
    kind = st.radio("Type", ["expense", "income"], horizontal=True, key="add_type")
    with st.form("add_transaction", clear_on_submit=True):
        left, right = st.columns(2)
        amount = left.number_input("Amount", min_value=0.01, value=100.00, step=10.00, format="%.2f")
        day = right.date_input("Date", value=dt.date.today(), key="add_date")
        description = st.text_input("Description", placeholder="e.g. UPI-SWIGGY")
        options = category_options(cats, kind)
        choice = st.selectbox("Category", ["Pick automatically"] + list(options), key="add_category")
        if st.form_submit_button("Add", type="primary"):
            category_id = options.get(choice)
            if category_id is None and description.strip():
                found = call(api.post, "/categorization/suggest", json={"description": description, "type": kind})
                if found and found["suggestion"]:
                    category_id = found["suggestion"]["category_id"]
            body = {
                "amount": f"{Decimal(str(amount)):.2f}", "type": kind, "date": day.isoformat(),
                "description": description.strip(), "category_id": category_id,
            }  # fmt: skip
            if call(api.post, "/transactions", json=body) is not None:
                st.toast("Transaction added", icon="✅")
                st.rerun()

# ----- filters -----
st.subheader("Your transactions")
f1, f2, f3, f4 = st.columns([1, 1.4, 1.6, 1.6])
type_filter = f1.selectbox("Type", ["All", "expense", "income"], key="flt_type")
category_filter = f2.selectbox("Category", ["All"] + sorted({c["name"] for c in cats}), key="flt_category")
search = f3.text_input("Search description", key="flt_search")
dates = f4.date_input("Dates", value=(), key="flt_dates")

params: dict = {"page_size": 20}
if type_filter != "All":
    params["type"] = type_filter
if category_filter != "All":
    matches = [c["id"] for c in cats if c["name"] == category_filter and (type_filter in ("All", c["type"]))]
    params["category_id"] = matches[0] if matches else -1
if search.strip():
    params["q"] = search.strip()
if isinstance(dates, tuple) and len(dates) == 2:
    params["date_from"], params["date_to"] = dates[0].isoformat(), dates[1].isoformat()

first = call(api.get, "/transactions", page=1, **params)
if first is None:
    st.stop()
pages = max(1, -(-first["total"] // first["page_size"]))
page = 1
if pages > 1:
    page = st.columns([1, 5])[0].number_input("Page", min_value=1, max_value=pages, value=1, step=1, key="txn_page")
data = first if page == 1 else call(api.get, "/transactions", page=int(page), **params)
items = data["items"] if data else []

st.caption(f"{first['total']} transaction(s)" + (f" · page {page} of {pages}" if pages > 1 else ""))
if items:
    st.dataframe(
        pd.DataFrame(
            {
                "Date": [t["date"] for t in items],
                "Description": [t["description"] or "(no description)" for t in items],
                "Category": [names_by_id.get(t["category_id"], "Uncategorized") for t in items],
                "Type": [t["type"] for t in items],
                "Amount": [format_money(t["amount"], signed=t["type"] == "income") if t["type"] == "income" else format_money("-" + t["amount"]) for t in items],
                "Source": [t["source"] for t in items],
            }
        ),
        hide_index=True,
        width="stretch",
        height="content",
    )
else:
    st.info("No transactions match. Add one above or import a bank statement.")

# ----- auto-categorize -----
with st.expander("Auto-categorize uncategorized transactions", icon=":material/auto_awesome:"):
    st.caption(
        "Uses your rules, then built-in merchant keywords, then a model learned from your own history. "
        "Transactions that already have a category are never changed."
    )
    if st.button("Preview what would change"):
        st.session_state["apply_preview"] = call(api.post, "/categorization/apply", dry_run="true")
    preview = st.session_state.get("apply_preview")
    if preview:
        st.write(f"{preview['categorized']} of {preview['examined']} uncategorized transactions can be categorized.")
        if preview["changes"]:
            st.dataframe(
                pd.DataFrame(preview["changes"])[["description", "category_name", "method"]],
                hide_index=True,
                width="stretch",
            )
        if preview["categorized"] and st.button("Apply", type="primary"):
            result = call(api.post, "/categorization/apply")
            st.session_state.pop("apply_preview", None)
            if result is not None:
                st.toast(f"Categorized {result['categorized']} transactions", icon="✅")
                st.rerun()

# ----- edit / delete -----
if items:
    with st.expander("Edit or delete a transaction", icon=":material/edit:"):
        labels = {t["id"]: f"{t['date']} · {t['description'] or '(no description)'} · {format_money(t['amount'])}" for t in items}
        chosen = st.selectbox("Transaction", list(labels), format_func=labels.get, key="edit_pick")
        txn = next(t for t in items if t["id"] == chosen)
        options = category_options(cats, txn["type"])
        current = names_by_id.get(txn["category_id"]) if txn["category_id"] else None
        with st.form(f"edit_{chosen}"):
            left, right = st.columns(2)
            new_amount = left.number_input("Amount", min_value=0.01, value=float(txn["amount"]), step=10.0, format="%.2f")
            new_date = right.date_input("Date", value=dt.date.fromisoformat(txn["date"]))
            new_description = st.text_input("Description", value=txn["description"])
            choices = ["(no category)"] + list(options)
            new_category = st.selectbox("Category", choices, index=choices.index(current) if current in choices else 0)
            save, remove = st.columns(2)
            do_save = save.form_submit_button("Save changes", type="primary", width="stretch")
            do_delete = remove.form_submit_button("Delete", width="stretch")
        if do_save:
            body = {
                "amount": f"{Decimal(str(new_amount)):.2f}", "date": new_date.isoformat(),
                "description": new_description.strip(), "category_id": options.get(new_category),
            }  # fmt: skip
            if call(api.patch, f"/transactions/{chosen}", json=body) is not None:
                st.toast("Saved", icon="✅")
                st.rerun()
        if do_delete:
            call(api.delete, f"/transactions/{chosen}")
            st.toast("Deleted", icon="🗑️")
            st.rerun()
