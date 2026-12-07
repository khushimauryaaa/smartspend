import pytest


def make_txn(client, headers, **overrides):
    payload = {"amount": "100.00", "type": "expense", "description": "Test", "date": "2026-10-01"}
    payload.update(overrides)
    response = client.post("/transactions", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_endpoints_require_authentication(client):
    assert client.get("/transactions").status_code == 401
    assert client.post("/transactions", json={}).status_code == 401


def test_create_transaction_keeps_exact_amount(client, headers, category_ids):
    food = category_ids("Food & Dining")
    txn = make_txn(client, headers, amount="250.50", category_id=food, description="Swiggy order")
    assert txn["amount"] == "250.50"
    assert txn["source"] == "manual"
    assert txn["category_id"] == food
    assert client.get(f"/transactions/{txn['id']}", headers=headers).json()["description"] == "Swiggy order"


@pytest.mark.parametrize("amount", ["0", "-5", "10.123", "1234567890123"])
def test_invalid_amounts_are_rejected(client, headers, amount):
    response = client.post(
        "/transactions", json={"amount": amount, "type": "expense", "date": "2026-10-01"}, headers=headers
    )
    assert response.status_code == 422


def test_category_must_match_transaction_type(client, headers, category_ids):
    salary = category_ids("Salary", "income")
    response = client.post(
        "/transactions",
        json={"amount": "50", "type": "expense", "category_id": salary, "date": "2026-10-01"},
        headers=headers,
    )
    assert response.status_code == 422


def test_cannot_use_another_users_category(client, headers, other_headers, category_ids):
    foreign = category_ids("Food & Dining")
    response = client.post(
        "/transactions",
        json={"amount": "50", "type": "expense", "category_id": foreign, "date": "2026-10-01"},
        headers=other_headers,
    )
    assert response.status_code == 404


def test_list_is_newest_first_and_paginated(client, headers):
    for day in range(1, 6):
        make_txn(client, headers, date=f"2026-10-0{day}", description=f"day {day}")

    page1 = client.get("/transactions", params={"page_size": 2}, headers=headers).json()
    assert page1["total"] == 5
    assert [t["description"] for t in page1["items"]] == ["day 5", "day 4"]

    page3 = client.get("/transactions", params={"page_size": 2, "page": 3}, headers=headers).json()
    assert [t["description"] for t in page3["items"]] == ["day 1"]


def test_list_filters(client, headers, category_ids):
    food = category_ids("Food & Dining")
    salary = category_ids("Salary", "income")
    make_txn(client, headers, description="Lunch", category_id=food, date="2026-10-03")
    make_txn(client, headers, description="Dinner", category_id=food, date="2026-10-20")
    make_txn(client, headers, description="Paycheck", type="income", category_id=salary, date="2026-10-25", amount="5000")

    def descriptions(**params):
        items = client.get("/transactions", params=params, headers=headers).json()["items"]
        return sorted(t["description"] for t in items)

    assert descriptions(type="income") == ["Paycheck"]
    assert descriptions(category_id=food) == ["Dinner", "Lunch"]
    assert descriptions(date_from="2026-10-10", date_to="2026-10-22") == ["Dinner"]
    assert descriptions(q="lun") == ["Lunch"]  # case-insensitive search


def test_search_treats_percent_as_literal_text(client, headers):
    make_txn(client, headers, description="100% cashback")
    make_txn(client, headers, description="Groceries")
    items = client.get("/transactions", params={"q": "100%"}, headers=headers).json()["items"]
    assert [t["description"] for t in items] == ["100% cashback"]


def test_page_size_is_limited(client, headers):
    assert client.get("/transactions", params={"page_size": 1000}, headers=headers).status_code == 422
    assert client.get("/transactions", params={"page": 0}, headers=headers).status_code == 422


def test_patch_updates_only_sent_fields(client, headers):
    txn = make_txn(client, headers, amount="100.00", description="Old")
    response = client.patch(f"/transactions/{txn['id']}", json={"description": "New"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["description"] == "New"
    assert response.json()["amount"] == "100.00"


def test_patch_can_clear_category(client, headers, category_ids):
    txn = make_txn(client, headers, category_id=category_ids("Transport"))
    response = client.patch(f"/transactions/{txn['id']}", json={"category_id": None}, headers=headers)
    assert response.status_code == 200
    assert response.json()["category_id"] is None


def test_patch_cannot_make_type_and_category_disagree(client, headers, category_ids):
    txn = make_txn(client, headers, category_id=category_ids("Transport"))
    response = client.patch(f"/transactions/{txn['id']}", json={"type": "income"}, headers=headers)
    assert response.status_code == 422
    # Changing both together to a consistent pair works.
    ok = client.patch(
        f"/transactions/{txn['id']}",
        json={"type": "income", "category_id": category_ids("Salary", "income")},
        headers=headers,
    )
    assert ok.status_code == 200


def test_patch_rejects_invalid_amount(client, headers):
    txn = make_txn(client, headers)
    assert client.patch(f"/transactions/{txn['id']}", json={"amount": "-1"}, headers=headers).status_code == 422


def test_delete_transaction(client, headers):
    txn = make_txn(client, headers)
    assert client.delete(f"/transactions/{txn['id']}", headers=headers).status_code == 204
    assert client.get(f"/transactions/{txn['id']}", headers=headers).status_code == 404
    assert client.delete(f"/transactions/{txn['id']}", headers=headers).status_code == 404


def test_users_cannot_access_each_others_transactions(client, headers, other_headers):
    txn = make_txn(client, headers, description="Private")

    assert client.get("/transactions", headers=other_headers).json()["total"] == 0
    assert client.get(f"/transactions/{txn['id']}", headers=other_headers).status_code == 404
    assert client.patch(f"/transactions/{txn['id']}", json={"description": "x"}, headers=other_headers).status_code == 404
    assert client.delete(f"/transactions/{txn['id']}", headers=other_headers).status_code == 404

    assert client.get(f"/transactions/{txn['id']}", headers=headers).json()["description"] == "Private"
