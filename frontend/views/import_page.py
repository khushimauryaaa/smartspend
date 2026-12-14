"""Import a bank statement CSV: preview, import, and undo."""

import pandas as pd
import streamlit as st

from api import ApiError
from formatting import format_money
from ui import call, require_login, show_error

api = require_login()
st.title("Import statement")
st.caption(
    "Export your bank statement as a CSV file and upload it here. You will see exactly what will happen "
    "before anything is saved, and importing the same file twice never creates duplicates."
)

uploaded = st.file_uploader("Bank statement (CSV)", type=["csv", "txt"], key="import_file")

with st.expander("Options (only if the preview looks wrong)"):
    date_format = st.selectbox(
        "Date format", ["auto", "DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD", "DD-MM-YYYY", "DD-MMM-YYYY"], key="import_date_format"
    )
    amount_sign = st.selectbox(
        "Amount sign",
        ["negative_is_expense", "positive_is_expense"],
        format_func=lambda v: "Spending is negative (most banks)" if v == "negative_is_expense" else "Spending is positive (credit cards)",
        key="import_sign",
    )
    auto_categorize = st.checkbox("Categorize automatically", value=True, key="import_auto")

form_data = {"date_format": date_format, "amount_sign": amount_sign, "auto_categorize": str(auto_categorize).lower()}

if uploaded is None:
    st.session_state.pop("import_preview", None)
else:
    content = uploaded.getvalue()
    signature = (uploaded.name, len(content), tuple(sorted(form_data.items())))
    if st.session_state.get("import_signature") != signature:
        st.session_state["import_signature"] = signature
        st.session_state.pop("import_preview", None)
        try:
            st.session_state["import_preview"] = api.upload("/imports/preview", uploaded.name, content, form_data)
        except ApiError as exc:
            show_error(exc)

    preview = st.session_state.get("import_preview")
    if preview:
        st.subheader("Preview")
        a, b, c, d = st.columns(4)
        a.metric("New transactions", preview["rows_new"])
        b.metric("Already imported", preview["rows_duplicate"])
        c.metric("Problem rows", preview["rows_invalid"])
        d.metric("Auto-categorized", preview["rows_categorizable"])
        st.caption(
            f"New income {format_money(preview['new_income_total'])} · new expenses {format_money(preview['new_expense_total'])} · "
            f"date format {preview['date_format']} · header on line {preview['header_line']}"
        )
        mapping = {k: v for k, v in preview["mapping"].items() if v}
        st.caption("Columns used: " + ", ".join(f"{k} → “{v}”" for k, v in mapping.items()))
        for warning in preview["warnings"]:
            st.warning(warning)

        if preview["sample"]:
            st.dataframe(
                pd.DataFrame(
                    {
                        "Line": [r["line"] for r in preview["sample"]],
                        "Date": [r["date"] for r in preview["sample"]],
                        "Description": [r["description"] for r in preview["sample"]],
                        "Type": [r["type"] for r in preview["sample"]],
                        "Amount": [format_money(r["amount"]) for r in preview["sample"]],
                        "Category": [r["suggested_category"] or "" for r in preview["sample"]],
                        "Status": ["already imported" if r["duplicate"] else "new" for r in preview["sample"]],
                    }
                ),
                hide_index=True,
                width="stretch",
            )
        if preview["errors"]:
            with st.expander(f"{preview['rows_invalid']} row(s) will be skipped"):
                for error in preview["errors"]:
                    st.write(f"Line {error['line']}: {error['message']}")

        if preview["rows_new"] == 0:
            st.info("Nothing new to import from this file.")
        elif st.button(f"Import {preview['rows_new']} transactions", type="primary"):
            try:
                result = api.upload("/imports/commit", uploaded.name, content, form_data)
            except ApiError as exc:
                show_error(exc)
            else:
                st.session_state.pop("import_signature", None)
                st.session_state.pop("import_preview", None)
                st.success(f"Imported {result['imported']} transactions ({result['categorized']} categorized automatically).")

# ----- history -----
st.divider()
st.subheader("Past imports")
batches = call(api.get, "/imports", default=[])
if not batches:
    st.caption("No imports yet.")
for batch in batches:
    left, middle, right = st.columns([3, 3, 1])
    left.write(f"**{batch['filename']}**")
    middle.caption(f"{batch['created_at'][:16].replace('T', ' ')} · {batch['rows_imported']} imported, {batch['rows_skipped']} skipped")
    if right.button("Undo", key=f"undo_{batch['id']}"):
        result = call(api.delete, f"/imports/{batch['id']}")
        if result is not None:
            st.session_state.pop("import_signature", None)
            st.toast(f"Removed {result['deleted']} transactions", icon="↩️")
            st.rerun()
