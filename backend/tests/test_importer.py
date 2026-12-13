"""Unit tests for the statement parser (no database, no HTTP)."""

import datetime as dt
from decimal import Decimal

import pytest

from app import importer
from app.importer import ImportFormatError, ParseOptions, parse_amount, parse_statement
from app.models import TransactionType

SIGNED = b"Date,Description,Amount\n2024-01-05,Coffee,-120.50\n2024-01-06,Salary,50000\n"

HDFC = (
    b"Account Statement,,,,,\n"
    b"Account No: 1234,,,,,\n"
    b",,,,,\n"
    b"Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
    b'05/01/24,UPI-SWIGGY,123,250.50,,"9,000.00"\n'
    b'06/01/24,SALARY JAN,456,,"1,23,456.00","1,32,456.00"\n'
    b",,,,,\n"
    b"Total,,,250.50,123456.00,\n"
)


def test_signed_amount_file():
    result = parse_statement(SIGNED)
    assert [(r.type, r.amount, r.description) for r in result.rows] == [
        (TransactionType.EXPENSE, Decimal("120.50"), "Coffee"),
        (TransactionType.INCOME, Decimal("50000"), "Salary"),
    ]
    assert result.rows[0].date == dt.date(2024, 1, 5)
    assert result.date_format == "YYYY-MM-DD"
    assert not result.problems and not result.warnings
    assert result.mapping.amount == "Amount"


def test_junk_lines_above_header_and_debit_credit_columns():
    result = parse_statement(HDFC)
    assert result.header_line == 4
    assert result.mapping.debit == "Withdrawal Amt."
    assert result.mapping.credit == "Deposit Amt."
    assert [(r.type, r.amount) for r in result.rows] == [
        (TransactionType.EXPENSE, Decimal("250.50")),
        (TransactionType.INCOME, Decimal("123456.00")),
    ]
    # The "Total" footer row is reported instead of being silently imported; the blank row is ignored.
    assert [p.line for p in result.problems] == [8]
    assert result.rows_total == 3


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("120", "120"),
        ("-120.50", "-120.50"),
        ("1,234.56", "1234.56"),
        ("1,23,456.78", "123456.78"),
        ("1.234,56", "1234.56"),
        ("12,50", "12.50"),
        ("₹ 1,000", "1000"),
        ("Rs. 500.00", "500.00"),
        ("$99.99", "99.99"),
        ("(1,200.00)", "-1200.00"),
        ("450.00 Dr", "-450.00"),
        ("450.00 Cr", "450.00"),
        ("100-", "-100"),
        ("+75", "75"),
        ("10.500", "10.50"),
    ],
)
def test_parse_amount_formats(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "abc", "NaN", "inf", "1.234", "12,3456", "1.2.3", "99999999999", "1e5"])
def test_parse_amount_rejects_garbage(raw):
    with pytest.raises(ValueError):
        parse_amount(raw)


@pytest.mark.parametrize(
    ("raw", "fmt", "expected"),
    [
        ("25/12/2024", "DD/MM/YYYY", dt.date(2024, 12, 25)),
        ("25-12-2024", "DD-MM-YYYY", dt.date(2024, 12, 25)),
        ("2024-12-25", "YYYY-MM-DD", dt.date(2024, 12, 25)),
        ("25-Dec-2024", "DD-MMM-YYYY", dt.date(2024, 12, 25)),
        ("25 Dec 2024", "DD MMM YYYY", dt.date(2024, 12, 25)),
        ("25/12/24", "DD/MM/YY", dt.date(2024, 12, 25)),
        ("12/25/2024", "MM/DD/YYYY", dt.date(2024, 12, 25)),
        ("2024-12-25 14:30:00", "YYYY-MM-DD", dt.date(2024, 12, 25)),
        ("25/12/2024 02:30 PM", "DD/MM/YYYY", dt.date(2024, 12, 25)),
    ],
)
def test_date_formats_are_detected(raw, fmt, expected):
    result = parse_statement(f"Date,Description,Amount\n{raw},X,-10\n".encode())
    assert result.date_format == fmt
    assert result.rows[0].date == expected


def test_ambiguous_dates_warn_and_assume_day_first():
    result = parse_statement(b"Date,Description,Amount\n05/01/2024,X,-10\n06/02/2024,Y,-5\n")
    assert result.rows[0].date == dt.date(2024, 1, 5)
    assert result.warnings and "DD/MM/YYYY" in result.warnings[0]


def test_explicit_date_format_overrides_detection():
    result = parse_statement(
        b"Date,Description,Amount\n05/01/2024,X,-10\n", ParseOptions(date_format="MM/DD/YYYY")
    )
    assert result.rows[0].date == dt.date(2024, 5, 1)
    assert not result.warnings


def test_unknown_date_format_option_is_rejected():
    with pytest.raises(ImportFormatError, match="Unknown date_format"):
        parse_statement(SIGNED, ParseOptions(date_format="banana"))


def test_bad_rows_are_reported_but_do_not_block_good_rows():
    data = b"Date,Description,Amount\n2024-01-05,Good,-10\n2024-01-06,Zero,0\n2024-13-45,BadDate,-5\n2024-01-07,BadAmt,abc\n"
    result = parse_statement(data)
    assert len(result.rows) == 1
    assert {p.line for p in result.problems} == {3, 4, 5}


def test_row_with_both_debit_and_credit_is_an_error():
    data = b"Date,Description,Debit,Credit\n2024-01-05,Odd,10,20\n2024-01-06,Fine,10,\n"
    result = parse_statement(data)
    assert len(result.rows) == 1
    assert "both" in result.problems[0].message.lower()


def test_type_column_with_unsigned_amounts():
    data = b"Date,Description,Amount,Dr/Cr\n2024-01-05,Shop,100,DR\n2024-01-06,Pay,500,CR\n2024-01-07,Odd,5,??\n"
    result = parse_statement(data)
    assert [r.type for r in result.rows] == [TransactionType.EXPENSE, TransactionType.INCOME]
    assert result.mapping.type == "Dr/Cr"
    assert len(result.problems) == 1


def test_positive_is_expense_option():
    result = parse_statement(
        b"Date,Description,Amount\n2024-01-05,Card charge,100\n2024-01-06,Refund,-30\n",
        ParseOptions(amount_sign="positive_is_expense"),
    )
    assert [r.type for r in result.rows] == [TransactionType.EXPENSE, TransactionType.INCOME]


def test_explicit_column_mapping():
    data = b"When,What,Sum\n2024-01-05,Tea,-3\n"
    with pytest.raises(ImportFormatError):
        parse_statement(data)  # nothing recognizable
    result = parse_statement(
        data, ParseOptions(date_column="when", description_column="WHAT", amount_column="Sum")
    )
    assert result.rows[0].description == "Tea"
    assert result.mapping.date == "When"


def test_explicit_column_that_does_not_exist():
    with pytest.raises(ImportFormatError, match="Nope"):
        parse_statement(SIGNED, ParseOptions(amount_column="Nope"))


@pytest.mark.parametrize("delimiter", [";", "\t", "|"])
def test_other_delimiters(delimiter):
    text = delimiter.join(["Date", "Description", "Amount"]) + "\n" + delimiter.join(["2024-01-05", "Tea", "-3"]) + "\n"
    result = parse_statement(text.encode())
    assert result.delimiter == delimiter
    assert result.rows[0].amount == Decimal("3")


def test_bom_cp1252_and_utf16():
    text = "Date,Description,Amount\n2024-01-05,Café ₹,-3\n"
    assert parse_statement(b"\xef\xbb\xbf" + text.encode("utf-8")).rows[0].description == "Café ₹"
    legacy = "Date,Description,Amount\n2024-01-05,Café,-3\n".encode("cp1252")
    assert parse_statement(legacy).rows[0].description == "Café"
    assert parse_statement(text.encode("utf-16")).rows[0].description == "Café ₹"


def test_binary_and_empty_files_are_rejected():
    with pytest.raises(ImportFormatError, match="binary"):
        parse_statement(b"PK\x03\x04\x00\x00\x00\x00 not a csv")
    with pytest.raises(ImportFormatError, match="empty"):
        parse_statement(b"   \n")


def test_header_without_transactions():
    with pytest.raises(ImportFormatError, match="no transactions"):
        parse_statement(b"Date,Description,Amount\n\n")


def test_too_many_rows(monkeypatch):
    monkeypatch.setattr(importer, "MAX_ROWS", 3)
    rows = "".join(f"2024-01-0{i},R{i},-1\n" for i in range(1, 6))
    with pytest.raises(ImportFormatError, match="Too many rows"):
        parse_statement(("Date,Description,Amount\n" + rows).encode())


def test_long_descriptions_are_truncated_and_whitespace_collapsed():
    result = parse_statement(f"Date,Description,Amount\n2024-01-05,\"{'a   b ' * 100}\",-1\n".encode())
    assert len(result.rows[0].description) <= importer.MAX_DESCRIPTION
    assert "  " not in result.rows[0].description


def test_hashes_are_stable_and_ignore_description_case_and_spacing():
    a = parse_statement(b"Date,Description,Amount\n2024-01-05,UPI  Swiggy,-10\n")
    b = parse_statement(b"Date,Description,Amount\n2024-01-05,upi swiggy,-10\n")
    assert a.rows[0].dedup_hash == b.rows[0].dedup_hash
    c = parse_statement(b"Date,Description,Amount\n2024-01-05,upi swiggy,-11\n")
    assert c.rows[0].dedup_hash != a.rows[0].dedup_hash


def test_identical_rows_in_one_file_get_distinct_hashes():
    data = b"Date,Description,Amount\n2024-01-05,Coffee,-3\n2024-01-05,Coffee,-3\n"
    first, second = parse_statement(data).rows
    assert first.dedup_hash != second.dedup_hash
    # A later statement that contains only one of them matches the first occurrence.
    only_one = parse_statement(b"Date,Description,Amount\n2024-01-05,Coffee,-3\n").rows[0]
    assert only_one.dedup_hash == first.dedup_hash
