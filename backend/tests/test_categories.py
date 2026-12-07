def test_endpoints_require_authentication(client):
    assert client.get("/categories").status_code == 401
    assert client.post("/categories", json={"name": "Pets", "type": "expense"}).status_code == 401


def test_create_and_list_category(client, headers):
    response = client.post("/categories", json={"name": "Pets", "type": "expense", "color": "#112233"}, headers=headers)
    assert response.status_code == 201
    assert response.json()["name"] == "Pets"

    names = [c["name"] for c in client.get("/categories", headers=headers).json()]
    assert "Pets" in names


def test_list_can_filter_by_type(client, headers):
    income = client.get("/categories", params={"type": "income"}, headers=headers).json()
    assert income and all(c["type"] == "income" for c in income)


def test_duplicate_name_and_type_is_rejected(client, headers):
    client.post("/categories", json={"name": "Pets", "type": "expense"}, headers=headers)
    duplicate = client.post("/categories", json={"name": "Pets", "type": "expense"}, headers=headers)
    assert duplicate.status_code == 409
    # The same name is fine for the other type ("Other" exists for both by default).
    assert client.post("/categories", json={"name": "Pets", "type": "income"}, headers=headers).status_code == 201


def test_invalid_color_and_blank_name_are_rejected(client, headers):
    assert client.post("/categories", json={"name": "Pets", "type": "expense", "color": "red"}, headers=headers).status_code == 422
    assert client.post("/categories", json={"name": "   ", "type": "expense"}, headers=headers).status_code == 422


def test_rename_and_recolor(client, headers):
    created = client.post("/categories", json={"name": "Pets", "type": "expense"}, headers=headers).json()
    response = client.patch(
        f"/categories/{created['id']}", json={"name": "Pet care", "color": "#abcdef"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["name"] == "Pet care"
    assert response.json()["color"] == "#abcdef"


def test_rename_to_existing_name_is_rejected(client, headers):
    created = client.post("/categories", json={"name": "Pets", "type": "expense"}, headers=headers).json()
    response = client.patch(f"/categories/{created['id']}", json={"name": "Transport"}, headers=headers)
    assert response.status_code == 409


def test_category_type_cannot_be_changed(client, headers):
    created = client.post("/categories", json={"name": "Pets", "type": "expense"}, headers=headers).json()
    response = client.patch(f"/categories/{created['id']}", json={"type": "income"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["type"] == "expense"


def test_deleting_category_keeps_its_transactions(client, headers, category_ids):
    food = category_ids("Food & Dining")
    txn = client.post(
        "/transactions",
        json={"amount": "250.50", "type": "expense", "category_id": food, "date": "2026-10-01"},
        headers=headers,
    ).json()

    assert client.delete(f"/categories/{food}", headers=headers).status_code == 204

    kept = client.get(f"/transactions/{txn['id']}", headers=headers).json()
    assert kept["category_id"] is None


def test_users_cannot_touch_each_others_categories(client, headers, other_headers, category_ids):
    food = category_ids("Food & Dining")

    # The other user has their own list, and cannot read, edit or delete this one.
    other_ids = {c["id"] for c in client.get("/categories", headers=other_headers).json()}
    assert food not in other_ids
    assert client.patch(f"/categories/{food}", json={"name": "Hacked"}, headers=other_headers).status_code == 404
    assert client.delete(f"/categories/{food}", headers=other_headers).status_code == 404

    names = [c["name"] for c in client.get("/categories", headers=headers).json()]
    assert "Food & Dining" in names and "Hacked" not in names
