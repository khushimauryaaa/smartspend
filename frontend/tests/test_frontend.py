import datetime as dt

import pytest
from streamlit.testing.v1 import AppTest

import api as frontend_api
from api import ApiClient, ApiError, error_message
from formatting import format_money, format_pct, month_label, recent_months

FRONTEND = frontend_api.__file__.rsplit("/", 1)[0]
TODAY = dt.date.today()


# ---------- formatting ----------
def test_format_money_uses_indian_grouping():
    assert format_money("0") == "₹0.00"
    assert format_money("999.5") == "₹999.50"
    assert format_money("1234.5") == "₹1,234.50"
    assert format_money("123456.78") == "₹1,23,456.78"
    assert format_money("12345678.9") == "₹1,23,45,678.90"
    assert format_money("-250") == "-₹250.00"
    assert format_money("250", signed=True) == "+₹250.00"
    assert format_money("oops") == "oops"


def test_format_pct_and_months():
    assert format_pct(12.34) == "+12.3%"
    assert format_pct(-5.0) == "-5.0%"
    assert format_pct(None) == "n/a"
    assert format_pct(40.0, signed=False) == "40.0%"
    assert month_label(dt.date(2026, 3, 1)) == "March 2026"
    assert recent_months(dt.date(2026, 2, 17), 3) == [dt.date(2026, 2, 1), dt.date(2026, 1, 1), dt.date(2025, 12, 1)]


# ---------- API client ----------
def test_login_and_requests(logged_in):
    assert logged_in.logged_in and logged_in.user["email"] == "asha@example.com"
    assert len(logged_in.get("/categories")) == 10


def test_wrong_password_is_a_readable_error(backend, monkeypatch):
    monkeypatch.setattr(frontend_api, "HTTP_FACTORY", lambda: backend)
    client = ApiClient()
    client.register("a@example.com", "correct-horse-1")
    other = ApiClient()
    with pytest.raises(ApiError) as exc:
        other.login("a@example.com", "wrong-password")
    assert exc.value.status == 401 and not other.logged_in


def test_validation_errors_are_flattened(logged_in):
    with pytest.raises(ApiError) as exc:
        logged_in.post("/transactions", json={"amount": "-5", "type": "expense", "date": "2024-01-01"})
    assert exc.value.status == 422 and "amount" in exc.value.message


def test_expired_access_token_is_refreshed_once(logged_in):
    first_refresh = logged_in.refresh_token
    logged_in.access_token = "not-a-valid-token"
    assert len(logged_in.get("/categories")) == 10
    assert logged_in.access_token != "not-a-valid-token" and logged_in.refresh_token is not None
    assert first_refresh is not None


def test_failed_refresh_logs_out(logged_in):
    logged_in.access_token, logged_in.refresh_token = "bad", "worse"
    with pytest.raises(ApiError) as exc:
        logged_in.get("/categories")
    assert exc.value.status == 401 and not logged_in.logged_in


def test_unreachable_api_gives_a_friendly_error():
    import httpx

    client = ApiClient(http=httpx.Client(base_url="http://127.0.0.1:9", timeout=1))
    with pytest.raises(ApiError) as exc:
        client.get("/health")
    assert exc.value.status == 0 and "Cannot reach" in exc.value.message


def test_error_message_shapes():
    import httpx

    assert error_message(httpx.Response(404, json={"detail": "Not here"})) == "Not here"
    assert error_message(httpx.Response(500, text="boom")) == "Request failed (500)"


# ---------- pages ----------
def run_page(name: str, client: ApiClient) -> AppTest:
    page = AppTest.from_file(f"{FRONTEND}/views/{name}.py", default_timeout=60)
    page.session_state["api"] = client
    return page.run()


def seed(client: ApiClient):
    cats = {c["name"]: c["id"] for c in client.get("/categories") if c["type"] == "expense"}
    salary = next(c["id"] for c in client.get("/categories") if c["name"] == "Salary")
    this_month = TODAY.replace(day=1).isoformat()
    last_month = (TODAY.replace(day=1) - dt.timedelta(days=1)).replace(day=1).isoformat()
    for amount, type_, cat, day, desc in [
        ("50000", "income", salary, this_month, "Salary"),
        ("3000", "expense", cats["Food & Dining"], this_month, "Dinner"),
        ("1000", "expense", cats["Transport"], this_month, "Uber"),
        ("2000", "expense", cats["Food & Dining"], last_month, "Dinner"),
    ]:
        client.post("/transactions", json={"amount": amount, "type": type_, "category_id": cat, "date": day, "description": desc})
    client.put("/budgets", json={"category_id": cats["Food & Dining"], "month": this_month, "limit_amount": "3200"})


@pytest.mark.parametrize("page", ["dashboard", "transactions", "import_page", "budgets", "settings"])
def test_every_page_renders_for_a_new_user(page, logged_in):
    at = run_page(page, logged_in)
    assert not at.exception, [e.value for e in at.exception]


@pytest.mark.parametrize("page", ["dashboard", "transactions", "import_page", "budgets", "settings"])
def test_every_page_renders_with_data(page, logged_in):
    seed(logged_in)
    at = run_page(page, logged_in)
    assert not at.exception, [e.value for e in at.exception]


def test_pages_refuse_to_render_when_signed_out(backend, monkeypatch):
    monkeypatch.setattr(frontend_api, "HTTP_FACTORY", lambda: backend)
    at = run_page("dashboard", ApiClient())
    assert not at.exception
    assert any("sign in" in w.value.lower() for w in at.warning)
    assert len(at.metric) == 0


def test_dashboard_shows_the_numbers(logged_in):
    seed(logged_in)
    at = run_page("dashboard", logged_in)
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Income"] == "₹50,000.00"
    assert metrics["Expenses"] == "₹4,000.00"
    assert metrics["Saved"] == "₹46,000.00"
    assert metrics["Savings rate"] == "92.0%"
    assert any("Food & Dining" in w.value for w in at.warning)  # 3000 of 3200 budget


def test_add_transaction_through_the_form(logged_in):
    at = run_page("transactions", logged_in)
    at.number_input[0].set_value(250.0)
    at.text_input[0].set_value("UPI-SWIGGY 123")
    at.button[0].click().run()  # the "Add" button of the form
    assert not at.exception, [e.value for e in at.exception]
    created = logged_in.get("/transactions")["items"]
    assert len(created) == 1 and created[0]["amount"] == "250.00"
    food = next(c["id"] for c in logged_in.get("/categories") if c["name"] == "Food & Dining")
    assert created[0]["category_id"] == food  # picked automatically


def test_login_form_signs_in(backend, monkeypatch):
    monkeypatch.setattr(frontend_api, "HTTP_FACTORY", lambda: backend)
    ApiClient().register("asha@example.com", "correct-horse-1", "Asha")

    at = AppTest.from_file(f"{FRONTEND}/app.py", default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    at.text_input(key="login_email").set_value("asha@example.com")
    at.text_input(key="login_password").set_value("wrong-password-1")
    at.button[0].click().run()
    assert at.error and not at.session_state["api"].logged_in

    at.text_input(key="login_password").set_value("correct-horse-1")
    at.button[0].click().run()
    assert at.session_state["api"].logged_in
    assert not at.exception, [e.value for e in at.exception]


def test_add_budget_and_rule_through_forms(logged_in):
    at = run_page("budgets", logged_in)
    at.button[0].click().run()  # "Save budget"
    assert not at.exception
    assert len(logged_in.get("/budgets")) == 1

    at = run_page("settings", logged_in)
    next(t for t in at.text_input if t.label == "Keyword").set_value("big bazaar")
    submit = [b for b in at.button if b.label == "Add rule"][0]
    submit.click().run()
    assert not at.exception
    assert [r["keyword"] for r in logged_in.get("/rules")] == ["big bazaar"]
