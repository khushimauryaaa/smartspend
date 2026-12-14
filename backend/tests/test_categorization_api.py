"""API tests: rules, suggestions, bulk apply, and categorization during import."""

import io

STATEMENT = (
    "Date,Description,Amount\n"
    "2024-01-05,UPI-SWIGGY-9981,-250.50\n"
    "2024-01-06,SALARY ACME,50000\n"
    "2024-01-07,Mystery Payee 77,-120\n"
)


def import_file(client, headers, content, path="/imports/commit", data=None):
    return client.post(
        path, headers=headers, files={"file": ("s.csv", io.BytesIO(content.encode()), "text/csv")}, data=data or {}
    )


def add_txn(client, headers, description, amount="100", type_="expense", category_id=None, date="2024-02-01"):
    body = {"amount": amount, "type": type_, "description": description, "date": date, "category_id": category_id}
    response = client.post("/transactions", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


# ---------- rules ----------
def test_rules_require_login(client):
    assert client.get("/rules").status_code == 401
    assert client.post("/categorization/suggest", json={"description": "x", "type": "expense"}).status_code == 401


def test_create_list_delete_rule(client, headers, category_ids):
    shopping = category_ids("Shopping")
    created = client.post("/rules", headers=headers, json={"keyword": "  Big  Bazaar ", "category_id": shopping})
    assert created.status_code == 201, created.text
    assert created.json()["keyword"] == "big bazaar"  # normalized
    assert [r["keyword"] for r in client.get("/rules", headers=headers).json()] == ["big bazaar"]
    assert client.delete(f"/rules/{created.json()['id']}", headers=headers).status_code == 204
    assert client.get("/rules", headers=headers).json() == []


def test_duplicate_and_invalid_rules(client, headers, category_ids):
    shopping = category_ids("Shopping")
    assert client.post("/rules", headers=headers, json={"keyword": "dmart", "category_id": shopping}).status_code == 201
    assert client.post("/rules", headers=headers, json={"keyword": "DMART", "category_id": shopping}).status_code == 409
    assert client.post("/rules", headers=headers, json={"keyword": "!!", "category_id": shopping}).status_code == 422
    assert client.post("/rules", headers=headers, json={"keyword": "x", "category_id": shopping}).status_code == 422
    assert client.post("/rules", headers=headers, json={"keyword": "abc", "category_id": 99999}).status_code == 404


def test_rules_are_private_to_each_user(client, headers, other_headers, category_ids):
    rule = client.post("/rules", headers=headers, json={"keyword": "dmart", "category_id": category_ids("Shopping")}).json()
    assert client.get("/rules", headers=other_headers).json() == []
    assert client.delete(f"/rules/{rule['id']}", headers=other_headers).status_code == 404
    # nor can someone attach a rule to a category that belongs to another user
    assert client.post("/rules", headers=other_headers, json={"keyword": "abc", "category_id": category_ids("Shopping")}).status_code == 404


# ---------- suggest ----------
def test_suggest_explains_where_the_answer_came_from(client, headers, category_ids):
    keyword = client.post("/categorization/suggest", headers=headers, json={"description": "UPI-ZOMATO", "type": "expense"})
    assert keyword.status_code == 200
    body = keyword.json()["suggestion"]
    assert (body["category_name"], body["method"], body["matched"]) == ("Food & Dining", "keyword", "zomato")

    client.post("/rules", headers=headers, json={"keyword": "zomato", "category_id": category_ids("Entertainment")})
    rule = client.post("/categorization/suggest", headers=headers, json={"description": "UPI-ZOMATO", "type": "expense"})
    assert (rule.json()["suggestion"]["category_name"], rule.json()["suggestion"]["method"]) == ("Entertainment", "rule")


def test_suggest_returns_null_when_unsure(client, headers):
    response = client.post("/categorization/suggest", headers=headers, json={"description": "qqq zzz", "type": "expense"})
    assert response.status_code == 200 and response.json() == {"suggestion": None}


# ---------- apply ----------
def test_apply_categorizes_only_uncategorized_transactions(client, headers, category_ids):
    entertainment = category_ids("Entertainment")
    swiggy = add_txn(client, headers, "UPI-SWIGGY")
    mystery = add_txn(client, headers, "Mystery Payee")
    kept = add_txn(client, headers, "Swiggy but I chose this", category_id=entertainment)

    dry = client.post("/categorization/apply?dry_run=true", headers=headers).json()
    assert (dry["dry_run"], dry["examined"], dry["categorized"], dry["unmatched"]) == (True, 2, 1, 1)
    assert client.get(f"/transactions/{swiggy['id']}", headers=headers).json()["category_id"] is None  # nothing saved

    done = client.post("/categorization/apply", headers=headers).json()
    assert (done["categorized"], done["unmatched"], done["by_method"]) == (1, 1, {"keyword": 1})
    assert done["changes"][0]["category_name"] == "Food & Dining"
    assert client.get(f"/transactions/{swiggy['id']}", headers=headers).json()["category_id"] == category_ids("Food & Dining")
    assert client.get(f"/transactions/{mystery['id']}", headers=headers).json()["category_id"] is None
    assert client.get(f"/transactions/{kept['id']}", headers=headers).json()["category_id"] == entertainment


def test_apply_does_not_touch_other_users(client, headers, other_headers):
    mine = add_txn(client, headers, "UPI-SWIGGY")
    client.post("/categorization/apply", headers=other_headers)
    assert client.get(f"/transactions/{mine['id']}", headers=headers).json()["category_id"] is None


def test_model_learns_from_corrections_through_the_api(client, headers, category_ids):
    health = category_ids("Health")
    for text in ["Golds Gym monthly", "golds gym fee", "GOLDS GYM FEB", "Golds gym quarter", "gym trainer", "fitness first fee", "fitness first"]:
        add_txn(client, headers, text, category_id=health)
    for text in ["tiffin center", "Tiffin service", "chai point", "TIFFIN LUNCH", "dhaba stop", "Sharma dhaba", "chai point mg road", "juice corner"]:
        add_txn(client, headers, text, category_id=category_ids("Food & Dining"))
    suggestion = client.post("/categorization/suggest", headers=headers, json={"description": "Golds gym renewal", "type": "expense"})
    body = suggestion.json()["suggestion"]
    assert (body["category_name"], body["method"]) == ("Health", "model")


# ---------- import integration ----------
def test_preview_shows_suggested_categories(client, headers):
    body = import_file(client, headers, STATEMENT, path="/imports/preview").json()
    assert body["rows_categorizable"] == 2
    assert [r["suggested_category"] for r in body["sample"]] == ["Food & Dining", "Salary", None]
    assert client.get("/transactions", headers=headers).json()["total"] == 0


def test_commit_assigns_categories(client, headers, category_ids):
    body = import_file(client, headers, STATEMENT).json()
    assert (body["imported"], body["categorized"]) == (3, 2)
    items = {t["description"]: t["category_id"] for t in client.get("/transactions", headers=headers).json()["items"]}
    assert items["UPI-SWIGGY-9981"] == category_ids("Food & Dining")
    assert items["SALARY ACME"] == category_ids("Salary", "income")
    assert items["Mystery Payee 77"] is None


def test_auto_categorize_can_be_switched_off(client, headers):
    body = import_file(client, headers, STATEMENT, data={"auto_categorize": "false"}).json()
    assert body["categorized"] == 0
    assert all(t["category_id"] is None for t in client.get("/transactions", headers=headers).json()["items"])
    preview = import_file(client, headers, STATEMENT, path="/imports/preview", data={"auto_categorize": "false"}).json()
    assert preview["rows_categorizable"] == 0
