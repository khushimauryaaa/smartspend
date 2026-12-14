"""Categories and categorization rules."""

import streamlit as st

from ui import call, categories, require_login

api = require_login()
st.title("Categories & rules")

cats = categories(api)
names_by_id = {c["id"]: c["name"] for c in cats}

categories_tab, rules_tab = st.tabs(["Categories", "Auto-categorization rules"])

with categories_tab:
    for kind in ("expense", "income"):
        st.subheader(kind.capitalize())
        for cat in [c for c in cats if c["type"] == kind]:
            left, right = st.columns([6, 1])
            left.markdown(f"<span style='color:{cat['color']}'>●</span> {cat['name']}", unsafe_allow_html=True)
            if right.button("Delete", key=f"del_cat_{cat['id']}"):
                call(api.delete, f"/categories/{cat['id']}")
                st.rerun()
    st.divider()
    with st.form("add_category", clear_on_submit=True):
        st.write("**New category**")
        name = st.text_input("Name")
        type_ = st.radio("Type", ["expense", "income"], horizontal=True)
        color = st.color_picker("Color", "#0d9488")
        if st.form_submit_button("Add category", type="primary"):
            if call(api.post, "/categories", json={"name": name, "type": type_, "color": color}) is not None:
                st.rerun()

with rules_tab:
    st.caption(
        "A rule says: if a description contains a keyword, use this category. Your rules always win over "
        "the built-in keywords and the learned model."
    )
    rules = call(api.get, "/rules", default=[])
    if not rules:
        st.info("No rules yet.")
    for rule in rules:
        left, middle, right = st.columns([3, 3, 1])
        left.code(rule["keyword"], language=None)
        middle.write(f"→ {names_by_id.get(rule['category_id'], '?')}")
        if right.button("Delete", key=f"del_rule_{rule['id']}"):
            call(api.delete, f"/rules/{rule['id']}")
            st.rerun()

    with st.form("add_rule", clear_on_submit=True):
        st.write("**New rule**")
        keyword = st.text_input("Keyword", placeholder="e.g. big bazaar")
        labels = {f"{c['name']} ({c['type']})": c["id"] for c in cats}
        category = st.selectbox("Category", list(labels))
        if st.form_submit_button("Add rule", type="primary"):
            if call(api.post, "/rules", json={"keyword": keyword, "category_id": labels[category]}) is not None:
                st.rerun()

    st.divider()
    st.write("**Try it**")
    test_left, test_right = st.columns([3, 1])
    sample = test_left.text_input("Description", placeholder="UPI-ZOMATO-12345", key="suggest_text")
    kind = test_right.selectbox("Type", ["expense", "income"], key="suggest_type")
    if sample.strip():
        found = call(api.post, "/categorization/suggest", json={"description": sample, "type": kind})
        suggestion = found["suggestion"] if found else None
        if suggestion:
            how = {"rule": "your rule", "keyword": "built-in keyword", "model": "learned from your history"}[suggestion["method"]]
            extra = f" “{suggestion['matched']}”" if suggestion["matched"] else f" ({suggestion['confidence']:.0%} sure)"
            st.success(f"**{suggestion['category_name']}**: from {how}{extra}")
        else:
            st.info("No confident match. This would stay uncategorized.")
