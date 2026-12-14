"""Insights: monthly summary, comparisons, alerts, recurring charges, trends."""

import datetime as dt

import pytest

from app import insights as calc

TODAY = dt.date.today()
THIS = calc.month_start(TODAY)
LAST = calc.add_months(THIS, -1)


def add(client, headers, amount, category_id=None, on=THIS, type_="expense", description="x"):
    body = {"amount": str(amount), "type": type_, "category_id": category_id, "date": on.isoformat(), "description": description}
    assert client.post("/transactions", headers=headers, json=body).status_code == 201


def summary(client, headers, month=None):
    url = "/insights/summary" + (f"?month={month}" if month else "")
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


# ---------- helpers ----------
def test_add_months_and_pct_change():
    assert calc.add_months(dt.date(2024, 11, 1), 3) == dt.date(2025, 2, 1)
    assert calc.add_months(dt.date(2024, 1, 1), -1) == dt.date(2023, 12, 1)
    assert calc.pct_change(calc.money(150), calc.money(100)) == 50.0
    assert calc.pct_change(calc.money(50), calc.money(100)) == -50.0
    assert calc.pct_change(calc.money(50), calc.money(0)) is None


def test_requires_login(client):
    assert client.get("/insights/summary").status_code == 401
    assert client.get("/insights/trends").status_code == 401


def test_empty_month(client, headers):
    body = summary(client, headers, "2020-01-15")
    assert (body["income"], body["expense"], body["net"], body["transactions"]) == ("0.00", "0.00", "0.00", 0)
    assert body["savings_rate"] is None and body["by_category"] == [] and body["projected_expense"] is None
    assert body["comparison"]["expense_change_pct"] is None


# ---------- totals and categories ----------
def test_totals_breakdown_and_comparison(client, headers, category_ids):
    food, transport, salary = category_ids("Food & Dining"), category_ids("Transport"), category_ids("Salary", "income")
    add(client, headers, 50000, salary, type_="income")
    add(client, headers, 3000, food, description="Big dinner")
    add(client, headers, 1000, transport)
    add(client, headers, 2000, food, on=LAST)
    add(client, headers, 1000, transport, on=LAST)
    add(client, headers, 500)  # uncategorized

    body = summary(client, headers)
    assert (body["income"], body["expense"], body["net"]) == ("50000.00", "4500.00", "45500.00")
    assert body["savings_rate"] == 91.0
    assert body["transactions"] == 4 + 0
    assert body["comparison"] == {
        "previous_income": "0.00", "previous_expense": "3000.00",
        "income_change_pct": None, "expense_change_pct": 50.0,
    }  # fmt: skip

    rows = {c["category_name"]: c for c in body["by_category"]}
    assert [c["category_name"] for c in body["by_category"]] == ["Food & Dining", "Transport", "Uncategorized"]
    assert rows["Food & Dining"]["amount"] == "3000.00" and rows["Food & Dining"]["change_pct"] == 50.0
    assert rows["Food & Dining"]["percent_of_expense"] == 66.7
    assert rows["Transport"]["change_pct"] == 0.0
    assert rows["Uncategorized"]["category_id"] is None and rows["Uncategorized"]["change_pct"] is None
    assert body["top_expenses"][0]["description"] == "Big dinner"
    assert body["top_expenses"][0]["category_name"] == "Food & Dining"


def test_pace_and_projection_only_for_the_current_month(client, headers):
    add(client, headers, 3100)
    current = summary(client, headers)
    days_in_month = (calc.add_months(THIS, 1) - THIS).days
    assert current["daily_average_expense"] is not None
    assert current["projected_expense"] is not None
    expected = round(3100 / TODAY.day * days_in_month, 2)
    assert float(current["projected_expense"]) == pytest.approx(expected, abs=0.02)

    add(client, headers, 3100, on=LAST)
    past = summary(client, headers, LAST.isoformat())
    assert past["projected_expense"] is None
    assert float(past["daily_average_expense"]) == pytest.approx(3100 / (THIS - LAST).days, abs=0.02)


def test_month_parameter_accepts_any_day_in_the_month(client, headers):
    add(client, headers, 100, on=LAST)
    assert summary(client, headers, LAST.replace(day=15).isoformat())["expense"] == "100.00"


# ---------- alerts ----------
def test_budget_alerts_for_warning_and_over(client, headers, category_ids):
    food, transport, shopping = category_ids("Food & Dining"), category_ids("Transport"), category_ids("Shopping")
    add(client, headers, 900, food)
    add(client, headers, 1200, transport)
    add(client, headers, 100, shopping)
    for category, limit in ((food, 1000), (transport, 1000), (shopping, 1000)):
        assert client.put("/budgets", headers=headers, json={"category_id": category, "month": THIS.isoformat(), "limit_amount": str(limit)}).status_code == 200

    alerts = summary(client, headers)["budget_alerts"]
    assert [(a["category_name"], a["level"]) for a in alerts] == [("Transport", "over"), ("Food & Dining", "warning")]
    assert alerts[1]["percent_used"] == 90.0


# ---------- recurring and unusual ----------
def test_recurring_charges_are_found(client, headers):
    for back in range(4):
        add(client, headers, 649, on=calc.add_months(THIS, -back), description=f"NETFLIX.COM {back}{back}{back}")
    add(client, headers, 300, description="One-off shop")
    add(client, headers, 100, on=LAST, description="Chai")
    add(client, headers, 900, on=calc.add_months(THIS, -2), description="Chai")  # same text, very different amounts

    recurring = summary(client, headers)["recurring"]
    assert len(recurring) == 1
    assert recurring[0]["description"].startswith("NETFLIX")
    assert (recurring[0]["amount"], recurring[0]["months_seen"]) == ("649.00", 4)


def test_unusual_spending_needs_history_and_a_big_jump(client, headers, category_ids):
    shopping, health = category_ids("Shopping"), category_ids("Health")
    add(client, headers, 1000, shopping, on=LAST)
    add(client, headers, 1000, shopping, on=calc.add_months(THIS, -2))
    add(client, headers, 3000, shopping)  # 3x the usual
    add(client, headers, 5000, health)  # no history, so it cannot be called unusual

    unusual = summary(client, headers)["unusual_spending"]
    assert [(u["category_name"], u["usual_amount"], u["ratio"]) for u in unusual] == [("Shopping", "1000.00", 3.0)]


# ---------- trends ----------
def test_trends_are_oldest_first_and_fill_empty_months(client, headers):
    add(client, headers, 1000, type_="income")
    add(client, headers, 400)
    add(client, headers, 250, on=calc.add_months(THIS, -2))

    months = client.get("/insights/trends?months=3", headers=headers).json()
    assert [m["month"] for m in months] == [calc.add_months(THIS, -2).isoformat(), LAST.isoformat(), THIS.isoformat()]
    assert [(m["income"], m["expense"], m["net"]) for m in months] == [
        ("0.00", "250.00", "-250.00"), ("0.00", "0.00", "0.00"), ("1000.00", "400.00", "600.00"),
    ]  # fmt: skip


def test_trends_validates_months(client, headers):
    assert client.get("/insights/trends?months=0", headers=headers).status_code == 422
    assert client.get("/insights/trends?months=25", headers=headers).status_code == 422
    assert len(client.get("/insights/trends", headers=headers).json()) == 6


def test_insights_are_private_to_each_user(client, headers, other_headers):
    add(client, headers, 777)
    assert summary(client, other_headers)["expense"] == "0.00"
    assert client.get("/insights/trends", headers=other_headers).json()[-1]["expense"] == "0.00"
