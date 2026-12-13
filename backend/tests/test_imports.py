"""API tests for statement import: preview, commit, duplicates, undo, isolation."""

import io

from app import importer

CSV = (
    "Date,Description,Amount\n"
    "2024-01-05,Swiggy,-250.50\n"
    "2024-01-06,Salary,50000\n"
    "2024-01-07,Uber,-120\n"
)


def upload(client, headers, content: str | bytes, path="/imports/commit", filename="jan.csv", data=None):
    raw = content.encode() if isinstance(content, str) else content
    return client.post(path, headers=headers, files={"file": (filename, io.BytesIO(raw), "text/csv")}, data=data or {})


def transactions(client, headers):
    return client.get("/transactions?page_size=100", headers=headers).json()


def test_requires_login(client):
    assert upload(client, {}, CSV).status_code == 401
    assert upload(client, {}, CSV, path="/imports/preview").status_code == 401
    assert client.get("/imports").status_code == 401


def test_preview_does_not_save_anything(client, headers):
    response = upload(client, headers, CSV, path="/imports/preview")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rows_total"] == 3 and body["rows_new"] == 3
    assert body["rows_duplicate"] == 0 and body["rows_invalid"] == 0
    assert body["new_income_total"] == "50000"
    assert body["new_expense_total"] == "370.50"
    assert body["mapping"]["amount"] == "Amount"
    assert body["date_format"] == "YYYY-MM-DD"
    assert len(body["sample"]) == 3
    assert transactions(client, headers)["total"] == 0
    assert client.get("/imports", headers=headers).json() == []


def test_commit_creates_import_transactions_and_a_batch(client, headers):
    response = upload(client, headers, CSV)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["imported"], body["skipped_duplicates"], body["skipped_invalid"]) == (3, 0, 0)

    page = transactions(client, headers)
    assert page["total"] == 3
    assert {t["source"] for t in page["items"]} == {"import"}
    swiggy = next(t for t in page["items"] if t["description"] == "Swiggy")
    assert swiggy["amount"] == "250.50" and swiggy["type"] == "expense" and swiggy["date"] == "2024-01-05"

    batches = client.get("/imports", headers=headers).json()
    assert len(batches) == 1
    assert batches[0]["id"] == body["batch_id"]
    assert (batches[0]["filename"], batches[0]["rows_imported"], batches[0]["rows_skipped"]) == ("jan.csv", 3, 0)


def test_importing_the_same_file_twice_adds_nothing(client, headers):
    upload(client, headers, CSV)
    again = upload(client, headers, CSV)
    assert again.status_code == 200
    body = again.json()
    assert body["batch_id"] is None
    assert (body["imported"], body["skipped_duplicates"]) == (0, 3)
    assert transactions(client, headers)["total"] == 3
    assert len(client.get("/imports", headers=headers).json()) == 1


def test_preview_flags_rows_that_are_already_imported(client, headers):
    upload(client, headers, CSV)
    body = upload(client, headers, CSV + "2024-01-08,Netflix,-199\n", path="/imports/preview").json()
    assert (body["rows_new"], body["rows_duplicate"]) == (1, 3)
    assert [row["duplicate"] for row in body["sample"]] == [True, True, True, False]


def test_overlapping_statements_only_add_new_rows(client, headers):
    upload(client, headers, CSV)
    overlap = "Date,Description,Amount\n2024-01-07,Uber,-120\n2024-01-09,Zomato,-300\n"
    body = upload(client, headers, overlap, filename="jan-feb.csv").json()
    assert (body["imported"], body["skipped_duplicates"]) == (1, 1)
    assert transactions(client, headers)["total"] == 4
    newest = client.get("/imports", headers=headers).json()[0]
    assert (newest["rows_total"], newest["rows_imported"], newest["rows_skipped"]) == (2, 1, 1)


def test_identical_rows_on_the_same_day_both_import(client, headers):
    data = "Date,Description,Amount\n2024-01-05,Coffee,-3\n2024-01-05,Coffee,-3\n"
    assert upload(client, headers, data).json()["imported"] == 2
    assert upload(client, headers, data).json()["imported"] == 0  # and re-import is still idempotent
    assert transactions(client, headers)["total"] == 2


def test_invalid_rows_are_reported_but_do_not_block_valid_ones(client, headers):
    data = CSV + "not-a-date,Bad,-5\n2024-01-10,Zero,0\n"
    body = upload(client, headers, data).json()
    assert (body["imported"], body["skipped_invalid"]) == (3, 2)
    assert {e["line"] for e in body["errors"]} == {5, 6}
    assert transactions(client, headers)["total"] == 3


def test_bank_style_file_with_debit_credit_columns(client, headers):
    data = (
        "Statement of Account\n\n"
        "Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        '05/01/24,UPI-SWIGGY,250.50,,"9,000.00"\n'
        '06/01/24,SALARY,,"1,23,456.00","1,32,456.00"\n'
    )
    body = upload(client, headers, data).json()
    assert body["imported"] == 2
    assert body["warnings"]  # dd/mm vs mm/dd is ambiguous for these dates
    items = transactions(client, headers)["items"]
    assert {(t["type"], t["amount"]) for t in items} == {("expense", "250.50"), ("income", "123456.00")}


def test_form_options_override_detection(client, headers):
    data = "When,What,Sum\n05/01/2024,Tea,-3\n"
    assert upload(client, headers, data).status_code == 422
    response = upload(
        client, headers, data,
        data={"date_column": "When", "description_column": "What", "amount_column": "Sum", "date_format": "MM/DD/YYYY"},
    )  # fmt: skip
    assert response.status_code == 201, response.text
    assert transactions(client, headers)["items"][0]["date"] == "2024-05-01"


def test_blank_form_fields_mean_detect(client, headers):
    response = upload(client, headers, CSV, data={"date_column": "", "amount_column": " ", "date_format": ""})
    assert response.status_code == 201


def test_unusable_files_return_422(client, headers):
    assert upload(client, headers, b"PK\x03\x04\x00\x00binary").status_code == 422
    assert upload(client, headers, "just some words\nno columns here\n").status_code == 422
    assert upload(client, headers, "Date,Description,Amount\n").status_code == 422
    response = upload(client, headers, CSV, data={"amount_sign": "sideways"})
    assert response.status_code == 422 and "amount_sign" in response.json()["detail"]


def test_too_large_file_returns_413(client, headers, monkeypatch):
    monkeypatch.setattr(importer, "MAX_UPLOAD_BYTES", 50)
    assert upload(client, headers, CSV * 5).status_code == 413


def test_filename_is_sanitized(client, headers):
    upload(client, headers, CSV, filename="C:\\Users\\asha\\Downloads\\hdfc jan.csv")
    assert client.get("/imports", headers=headers).json()[0]["filename"] == "hdfc jan.csv"


def test_undo_removes_the_import_and_allows_reimport(client, headers):
    manual = client.post(
        "/transactions", headers=headers, json={"amount": "10", "type": "expense", "date": "2024-01-01", "description": "mine"}
    )
    assert manual.status_code == 201
    batch_id = upload(client, headers, CSV).json()["batch_id"]

    undo = client.delete(f"/imports/{batch_id}", headers=headers)
    assert undo.status_code == 200
    assert undo.json() == {"batch_id": batch_id, "deleted": 3}
    assert [t["description"] for t in transactions(client, headers)["items"]] == ["mine"]
    assert client.get("/imports", headers=headers).json() == []
    assert client.delete(f"/imports/{batch_id}", headers=headers).status_code == 404

    assert upload(client, headers, CSV).json()["imported"] == 3


def test_users_cannot_see_or_undo_each_others_imports(client, headers, other_headers):
    batch_id = upload(client, headers, CSV).json()["batch_id"]
    assert client.get("/imports", headers=other_headers).json() == []
    assert client.delete(f"/imports/{batch_id}", headers=other_headers).status_code == 404
    assert transactions(client, headers)["total"] == 3
    # The same statement is independent per user: the other user can import it too.
    assert upload(client, other_headers, CSV).json()["imported"] == 3
    assert transactions(client, other_headers)["total"] == 3
