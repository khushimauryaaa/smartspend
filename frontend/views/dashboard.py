"""Dashboard: this month at a glance, where the money went, and what to watch."""

import datetime as dt

import pandas as pd
import plotly.express as px
import streamlit as st

from formatting import format_money, format_pct, month_label, recent_months
from ui import call, categories, require_login

api = require_login()
st.title("Dashboard")

months = recent_months(dt.date.today(), 12)
month = st.selectbox("Month", months, format_func=month_label, key="dash_month")

summary = call(api.get, "/insights/summary", month=month.isoformat())
trends = call(api.get, "/insights/trends", months=6, default=[])
if summary is None:
    st.stop()

if summary["transactions"] == 0:
    st.info(f"No transactions in {month_label(month)} yet. Add some on **Transactions**, or **Import statement**.")

# ----- headline numbers -----
comparison = summary["comparison"]
income_col, expense_col, net_col, rate_col = st.columns(4)
income_col.metric(
    "Income",
    format_money(summary["income"]),
    delta=format_pct(comparison["income_change_pct"]) if comparison["income_change_pct"] is not None else None,
)
expense_col.metric(
    "Expenses",
    format_money(summary["expense"]),
    delta=format_pct(comparison["expense_change_pct"]) if comparison["expense_change_pct"] is not None else None,
    delta_color="inverse",  # spending up is bad
)
net_col.metric("Saved", format_money(summary["net"]))
rate_col.metric("Savings rate", format_pct(summary["savings_rate"], signed=False))

if summary["projected_expense"] is not None:
    st.caption(
        f"At this pace you will spend about **{format_money(summary['projected_expense'])}** this month "
        f"({format_money(summary['daily_average_expense'])} per day)."
    )

# ----- budget alerts and unusual spending -----
for alert in summary["budget_alerts"]:
    message = (
        f"**{alert['category_name']}**: {format_money(alert['spent'])} of {format_money(alert['limit_amount'])} "
        f"({alert['percent_used']:.0f}% of budget)"
    )
    (st.error if alert["level"] == "over" else st.warning)(message, icon="🚨" if alert["level"] == "over" else "⚠️")
for item in summary["unusual_spending"]:
    st.warning(
        f"**{item['category_name']}** is {item['ratio']:.1f}x higher than usual: "
        f"{format_money(item['amount'])} vs about {format_money(item['usual_amount'])}.",
        icon="📈",
    )

# ----- charts -----
colors = {c["name"]: c["color"] for c in categories(api)}
colors["Uncategorized"] = "#94a3b8"
left, right = st.columns(2)

with left:
    st.subheader("Where the money went")
    if summary["by_category"]:
        frame = pd.DataFrame(summary["by_category"])
        frame["amount"] = frame["amount"].astype(float)
        figure = px.pie(frame, names="category_name", values="amount", hole=0.55, color="category_name", color_discrete_map=colors)
        figure.update_traces(textposition="inside", textinfo="percent")
        figure.update_layout(margin=dict(t=10, b=10, l=10, r=10), legend_title_text="")
        st.plotly_chart(figure, width="stretch")
    else:
        st.caption("No expenses this month.")

with right:
    st.subheader("Last 6 months")
    frame = pd.DataFrame(trends)
    if not frame.empty and (frame[["income", "expense"]].astype(float).sum().sum() > 0):
        frame["month"] = pd.to_datetime(frame["month"]).dt.strftime("%b %Y")
        long = frame.melt(id_vars="month", value_vars=["income", "expense"], var_name="kind", value_name="amount")
        long["amount"] = long["amount"].astype(float)
        figure = px.bar(
            long, x="month", y="amount", color="kind", barmode="group",
            color_discrete_map={"income": "#10b981", "expense": "#ef4444"},
        )  # fmt: skip
        figure.update_layout(margin=dict(t=10, b=10, l=10, r=10), legend_title_text="", xaxis_title=None, yaxis_title=None)
        st.plotly_chart(figure, width="stretch")
    else:
        st.caption("Not enough history yet.")

# ----- details -----
if summary["by_category"]:
    st.subheader("Category breakdown")
    table = pd.DataFrame(
        {
            "Category": [c["category_name"] for c in summary["by_category"]],
            "Spent": [format_money(c["amount"]) for c in summary["by_category"]],
            "Share": [f"{c['percent_of_expense']:.1f}%" for c in summary["by_category"]],
            "Last month": [format_money(c["previous_amount"]) for c in summary["by_category"]],
            "Change": [format_pct(c["change_pct"]) for c in summary["by_category"]],
        }
    )
    st.dataframe(table, hide_index=True, width="stretch")

bottom_left, bottom_right = st.columns(2)
with bottom_left:
    st.subheader("Biggest expenses")
    if summary["top_expenses"]:
        st.dataframe(
            pd.DataFrame(
                {
                    "Date": [t["date"] for t in summary["top_expenses"]],
                    "Description": [t["description"] or "(no description)" for t in summary["top_expenses"]],
                    "Category": [t["category_name"] or "Uncategorized" for t in summary["top_expenses"]],
                    "Amount": [format_money(t["amount"]) for t in summary["top_expenses"]],
                }
            ),
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("Nothing yet.")

with bottom_right:
    st.subheader("Repeating charges")
    if summary["recurring"]:
        st.dataframe(
            pd.DataFrame(
                {
                    "Description": [r["description"] for r in summary["recurring"]],
                    "Usually": [format_money(r["amount"]) for r in summary["recurring"]],
                    "Months seen": [r["months_seen"] for r in summary["recurring"]],
                    "Last charged": [r["last_date"] for r in summary["recurring"]],
                }
            ),
            hide_index=True,
            width="stretch",
        )
        monthly = sum(float(r["amount"]) for r in summary["recurring"])
        st.caption(f"About **{format_money(monthly)}** a month goes to repeating charges.")
    else:
        st.caption("No subscriptions or repeating bills detected yet (needs the same charge in 3+ months).")
