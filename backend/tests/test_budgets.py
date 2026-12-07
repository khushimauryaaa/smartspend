def add_expense(client, headers, category_id, amount, date):
    response = client.post(
        "/transactions",
        json={"amount": amount, "type": "expense", "category_id": category_id, "date": date},
        headers=headers,
    )
    assert response.status_code == 201, response.text


def set_budget(client, headers, category_id, limit="5000", month="2026-10-01"):
    return client.put(
        "/budgets", json={"category_id": category_id, "month": month, "limit_amount": limit}, headers=headers
    )


def test_endpoints_require_authentication(client):
    assert client.get("/budgets").status_code == 401
    assert client.put("/budgets", json={}).status_code == 401


def test_set_budget_normalizes_month_to_first_day(client, headers, category_ids):
    response = set_budget(client, headers, category_ids("Food & Dining"), month="2026-10-17")
    assert response.status_code == 200
    assert response.json()["month"] == "2026-10-01"
    assert response.json()["limit_amount"] == "5000.00"


def test_setting_again_updates_instead_of_duplicating(client, headers, category_ids):
    food = category_ids("Food & Dining")
    first = set_budget(client, headers, food, limit="5000").json()
    second = set_budget(client, headers, food, limit="6500", month="2026-10-20").json()
    assert second["id"] == first["id"]
    assert second["limit_amount"] == "6500.00"
    assert len(client.get("/budgets", params={"month": "2026-10-01"}, headers=headers).json()) == 1


def test_budget_only_for_expense_categories(client, headers, category_ids):
    assert set_budget(client, headers, category_ids("Salary", "income")).status_code == 422


def test_budget_limit_must_be_positive(client, headers, category_ids):
    assert set_budget(client, headers, category_ids("Food & Dining"), limit="0").status_code == 422


def test_cannot_budget_another_users_category(client, headers, other_headers, category_ids):
    assert set_budget(client, other_headers, category_ids("Food & Dining")).status_code == 404


def test_status_shows_spent_remaining_and_percent(client, headers, category_ids):
    food = category_ids("Food & Dining")
    transport = category_ids("Transport")
    set_budget(client, headers, food, limit="1000")
    add_expense(client, headers, food, "250.50", "2026-10-03")
    add_expense(client, headers, food, "249.50", "2026-10-28")
    add_expense(client, headers, food, "400", "2026-09-30")  # other month: ignored
    add_expense(client, headers, transport, "999", "2026-10-05")  # other category: ignored
    client.post(  # income is not spending
        "/transactions",
        json={"amount": "700", "type": "income", "category_id": category_ids("Salary", "income"), "date": "2026-10-05"},
        headers=headers,
    )

    [status] = client.get("/budgets", params={"month": "2026-10-15"}, headers=headers).json()
    assert status["category_name"] == "Food & Dining"
    assert status["spent"] == "500.00"
    assert status["remaining"] == "500.00"
    assert status["percent_used"] == 50.0
    assert status["over_budget"] is False


def test_over_budget_is_flagged(client, headers, category_ids):
    food = category_ids("Food & Dining")
    set_budget(client, headers, food, limit="100")
    add_expense(client, headers, food, "130", "2026-10-05")

    [status] = client.get("/budgets", params={"month": "2026-10-01"}, headers=headers).json()
    assert status["over_budget"] is True
    assert status["remaining"] == "-30.00"
    assert status["percent_used"] == 130.0


def test_budget_with_no_spending(client, headers, category_ids):
    set_budget(client, headers, category_ids("Health"), limit="2000")
    [status] = client.get("/budgets", params={"month": "2026-10-01"}, headers=headers).json()
    assert status["spent"] == "0.00"
    assert status["percent_used"] == 0.0


def test_delete_budget_and_isolation(client, headers, other_headers, category_ids):
    budget = set_budget(client, headers, category_ids("Food & Dining")).json()

    assert client.delete(f"/budgets/{budget['id']}", headers=other_headers).status_code == 404
    assert client.get("/budgets", params={"month": "2026-10-01"}, headers=other_headers).json() == []

    assert client.delete(f"/budgets/{budget['id']}", headers=headers).status_code == 204
    assert client.get("/budgets", params={"month": "2026-10-01"}, headers=headers).json() == []
