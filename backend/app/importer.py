"""Parse bank statement CSV files into transactions.

This module is pure: bytes in, parsed rows out. It never touches the database, which keeps it
easy to test against many messy real-world file shapes. The import endpoints build on it.

Banks export wildly different CSVs, so the parser is deliberately forgiving about the *shape*
(delimiter, encoding, junk lines above the header, column names, date and number formats) but
strict about the *content*: a row is either fully understood or reported as a problem. It never
guesses an amount.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from app.models import TransactionType

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10_000
MAX_DESCRIPTION = 255
HEADER_SEARCH_ROWS = 30
MIN_YEAR = 1990
MAX_AMOUNT = Decimal(10) ** 10  # Numeric(12, 2) holds at most 10 integer digits

AMOUNT_SIGNS = ("negative_is_expense", "positive_is_expense")


class ImportFormatError(ValueError):
    """The file as a whole cannot be imported (not a statement, wrong columns, too big...)."""


@dataclass
class ParseOptions:
    """Optional overrides. Anything left as None / "auto" is detected from the file."""

    date_column: str | None = None
    description_column: str | None = None
    amount_column: str | None = None
    debit_column: str | None = None
    credit_column: str | None = None
    type_column: str | None = None
    date_format: str = "auto"
    amount_sign: str = "negative_is_expense"


@dataclass
class Mapping:
    """Which columns were used (the names as written in the file's header row)."""

    date: str | None = None
    description: str | None = None
    amount: str | None = None
    debit: str | None = None
    credit: str | None = None
    type: str | None = None


@dataclass
class ParsedRow:
    line: int
    date: dt.date
    type: TransactionType
    amount: Decimal
    description: str
    dedup_hash: str = ""


@dataclass
class RowProblem:
    line: int
    message: str


@dataclass
class ParsedStatement:
    rows: list[ParsedRow] = field(default_factory=list)
    problems: list[RowProblem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    mapping: Mapping = field(default_factory=Mapping)
    date_format: str = ""
    delimiter: str = ","
    header_line: int = 0
    rows_total: int = 0  # data rows examined (blank and footer-like rows excluded)


# ---------------------------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------------------------
def decode_text(data: bytes) -> str:
    """Decode uploaded bytes. Tries UTF-16 (BOM), UTF-8, then Windows-1252, then Latin-1."""
    if not data.strip():
        raise ImportFormatError("The file is empty.")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ImportFormatError("The file looks corrupted (invalid UTF-16).") from exc
    if b"\x00" in data:
        raise ImportFormatError("This looks like a binary file (e.g. Excel or PDF). Please export a CSV file.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")  # never fails


def detect_delimiter(text: str) -> str:
    """Pick the delimiter that splits most lines into the same (>= 2) number of fields."""
    lines = [ln for ln in text.splitlines() if ln.strip()][:60]
    best: tuple[int, int, str] | None = None
    for delimiter in (",", ";", "\t", "|"):
        counts = Counter(len(next(csv.reader([ln], delimiter=delimiter), [])) for ln in lines)
        counts = Counter({n: c for n, c in counts.items() if n >= 2})
        if not counts:
            continue
        n_fields, n_lines = max(counts.items(), key=lambda item: (item[1], item[0]))
        candidate = (n_lines, n_fields, delimiter)
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    if best is None:
        raise ImportFormatError("Could not find any columns. Is this a CSV file?")
    return best[2]


def _read_table(text: str, delimiter: str) -> list[tuple[int, list[str]]]:
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    table: list[tuple[int, list[str]]] = []
    try:
        for row in reader:
            table.append((reader.line_num, row))
    except csv.Error as exc:
        raise ImportFormatError(f"Could not read the CSV file: {exc}") from exc
    return table


# ---------------------------------------------------------------------------------------------
# Finding the header row and the columns
# ---------------------------------------------------------------------------------------------
def normalize_header(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


# Exact (normalized) header names, in priority order.
_DATE_NAMES = ["date", "transaction date", "txn date", "posting date", "post date", "booking date", "value date"]
_DESC_NAMES = [
    "description", "narration", "particulars", "transaction details", "details",
    "transaction remarks", "remarks", "memo", "payee", "merchant", "name",
]  # fmt: skip
_AMOUNT_NAMES = ["amount", "transaction amount", "txn amount", "amt"]
_DEBIT_NAMES = [
    "debit", "debit amount", "withdrawal amt", "withdrawal amount", "withdrawals",
    "withdrawal", "dr", "paid out", "money out",
]  # fmt: skip
_CREDIT_NAMES = [
    "credit", "credit amount", "deposit amt", "deposit amount", "deposits",
    "deposit", "cr", "paid in", "money in",
]  # fmt: skip
_TYPE_NAMES = ["dr cr", "cr dr", "debit credit", "credit debit"]

# Fallback: a short header that contains one of these words.
_DATE_WORDS = {"date"}
_DESC_WORDS = {"description", "narration", "particulars", "remarks"}
_AMOUNT_WORDS = {"amount"}
_DEBIT_WORDS = {"debit", "withdrawal", "withdrawals"}
_CREDIT_WORDS = {"credit", "deposit", "deposits"}


@dataclass
class _Columns:
    date: int | None = None
    description: int | None = None
    amount: int | None = None
    debit: int | None = None
    credit: int | None = None
    type: int | None = None


def _find(norm: list[str], names: list[str], words: set[str], used: set[int], exclude: set[str] = frozenset()) -> int | None:
    for name in names:
        for i, header in enumerate(norm):
            if i not in used and header == name:
                return i
    for i, header in enumerate(norm):
        tokens = header.split()
        if i in used or not tokens or len(tokens) > 4:
            continue
        if words & set(tokens) and not (exclude & set(tokens)):
            return i
    return None


def _explicit(norm: list[str], name: str | None) -> int | None | bool:
    """Index of an explicitly requested column; None if not requested; False if not in this row."""
    if name is None:
        return None
    wanted = normalize_header(name)
    for i, header in enumerate(norm):
        if header and header == wanted:
            return i
    return False


def _resolve_columns(cells: list[str], options: ParseOptions) -> _Columns | None:
    """Try to read `cells` as the header row. Returns None if it does not qualify."""
    norm = [normalize_header(c) for c in cells]
    cols = _Columns()
    used: set[int] = set()

    for attr, name in (
        ("date", options.date_column),
        ("description", options.description_column),
        ("amount", options.amount_column),
        ("debit", options.debit_column),
        ("credit", options.credit_column),
        ("type", options.type_column),
    ):
        found = _explicit(norm, name)
        if found is False:
            return None  # a requested column is not in this row, so this is not the header
        if found is not None:
            setattr(cols, attr, found)
            used.add(found)

    if cols.date is None:
        cols.date = _find(norm, _DATE_NAMES, _DATE_WORDS, used)
        if cols.date is not None:
            used.add(cols.date)
    if cols.description is None:
        cols.description = _find(norm, _DESC_NAMES, _DESC_WORDS, used)
        if cols.description is not None:
            used.add(cols.description)

    explicit_split = options.debit_column is not None or options.credit_column is not None
    if cols.amount is None and not explicit_split:
        cols.amount = _find(norm, _AMOUNT_NAMES, _AMOUNT_WORDS, used, exclude={"balance", "debit", "credit"})
        if cols.amount is not None:
            used.add(cols.amount)
    if cols.amount is None:
        if cols.debit is None:
            cols.debit = _find(norm, _DEBIT_NAMES, _DEBIT_WORDS, used, exclude={"balance"})
            if cols.debit is not None:
                used.add(cols.debit)
        if cols.credit is None:
            cols.credit = _find(norm, _CREDIT_NAMES, _CREDIT_WORDS, used, exclude={"balance"})
            if cols.credit is not None:
                used.add(cols.credit)
    if cols.amount is not None and cols.type is None:
        for i, header in enumerate(norm):
            if i not in used and header in _TYPE_NAMES:
                cols.type = i
                used.add(i)
                break

    if cols.date is None:
        return None
    if cols.amount is None and cols.debit is None and cols.credit is None:
        return None
    return cols


def _find_header(table: list[tuple[int, list[str]]], options: ParseOptions) -> tuple[int, _Columns, list[str]]:
    seen = 0
    for index, (_line, cells) in enumerate(table):
        if not any(c.strip() for c in cells):
            continue
        seen += 1
        if seen > HEADER_SEARCH_ROWS:
            break
        cols = _resolve_columns(cells, options)
        if cols is not None:
            return index, cols, cells
    requested = [
        n
        for n in (
            options.date_column, options.description_column, options.amount_column,
            options.debit_column, options.credit_column, options.type_column,
        )
        if n
    ]  # fmt: skip
    if requested:
        raise ImportFormatError(
            f"Could not find a header row containing the column(s) {', '.join(repr(n) for n in requested)} "
            f"in the first {HEADER_SEARCH_ROWS} lines."
        )
    raise ImportFormatError(
        "Could not find the header row. The file needs a header with a date column and an amount "
        "column (or separate debit/credit columns), e.g. 'Date, Description, Amount'."
    )


# ---------------------------------------------------------------------------------------------
# Parsing values
# ---------------------------------------------------------------------------------------------
_CURRENCY = re.compile(r"(₹|\$|€|£|\brs\.?|\binr\b|\busd\b|\beur\b|\bgbp\b)", re.IGNORECASE)
_DRCR = re.compile(r"^(.*?)\s*\b(dr|cr)\b\.?$", re.IGNORECASE)
_THOUSANDS = re.compile(r"^\d{1,3}(,\d{2,3})*,\d{3}$")


def parse_amount(raw: str) -> Decimal:
    """Parse a money string into a signed Decimal. Raises ValueError with a readable message."""
    s = raw.replace("\xa0", " ").strip()
    if not s:
        raise ValueError("Amount is empty")
    negative = False

    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    match = _DRCR.match(s)
    if match:
        s = match.group(1).strip()
        if match.group(2).lower() == "dr":
            negative = True
    s = _CURRENCY.sub("", s).replace(" ", "")
    if s.endswith("-"):
        negative, s = True, s[:-1]
    if s.startswith("-"):
        negative, s = True, s[1:]
    elif s.startswith("+"):
        s = s[1:]

    if not s or not re.fullmatch(r"[\d.,]+", s):
        raise ValueError(f"Cannot read amount '{raw.strip()}'")

    if "," in s and "." in s:
        if s.rfind(".") > s.rfind(","):
            s = s.replace(",", "")  # 1,234.56
        else:
            s = s.replace(".", "").replace(",", ".")  # 1.234,56
    elif "," in s:
        if _THOUSANDS.match(s):
            s = s.replace(",", "")  # 1,234 / 1,23,456
        elif re.fullmatch(r"\d+,\d{1,2}", s):
            s = s.replace(",", ".")  # 12,50
        else:
            raise ValueError(f"Cannot read amount '{raw.strip()}'")

    if not re.fullmatch(r"\d+(\.\d+)?", s):
        raise ValueError(f"Cannot read amount '{raw.strip()}'")
    if "." in s:
        whole, frac = s.split(".")
        if len(frac) > 2:
            if frac[2:].strip("0"):
                raise ValueError(f"Amount '{raw.strip()}' has more than 2 decimal places")
            frac = frac[:2]
        s = f"{whole}.{frac}"
    try:
        value = Decimal(s)
    except InvalidOperation as exc:  # pragma: no cover - guarded by the regex above
        raise ValueError(f"Cannot read amount '{raw.strip()}'") from exc
    if value >= MAX_AMOUNT:
        raise ValueError(f"Amount '{raw.strip()}' is too large")
    return -value if negative else value


# (friendly name, strptime format) in priority order: day-first before month-first.
DATE_FORMATS: list[tuple[str, str]] = [
    ("DD/MM/YYYY", "%d/%m/%Y"),
    ("DD-MM-YYYY", "%d-%m-%Y"),
    ("DD.MM.YYYY", "%d.%m.%Y"),
    ("YYYY-MM-DD", "%Y-%m-%d"),
    ("YYYY/MM/DD", "%Y/%m/%d"),
    ("DD-MMM-YYYY", "%d-%b-%Y"),
    ("DD MMM YYYY", "%d %b %Y"),
    ("DD MMMM YYYY", "%d %B %Y"),
    ("DD/MM/YY", "%d/%m/%y"),
    ("DD-MM-YY", "%d-%m-%y"),
    ("DD.MM.YY", "%d.%m.%y"),
    ("DD-MMM-YY", "%d-%b-%y"),
    ("DD MMM YY", "%d %b %y"),
    ("MM/DD/YYYY", "%m/%d/%Y"),
    ("MM-DD-YYYY", "%m-%d-%Y"),
    ("MM/DD/YY", "%m/%d/%y"),
    ("MMM DD, YYYY", "%b %d, %Y"),
    ("MMMM DD, YYYY", "%B %d, %Y"),
    ("YYYYMMDD", "%Y%m%d"),
]
_STRPTIME = dict(DATE_FORMATS)
_AMBIGUOUS_TWIN = {"DD/MM/YYYY": "MM/DD/YYYY", "DD/MM/YY": "MM/DD/YY"}

_TIME_SUFFIX = re.compile(r"[\sT]+\d{1,2}:\d{2}(:\d{2})?(\.\d+)?\s*([ap]m)?\s*(z|[+-]\d{2}:?\d{2})?$", re.IGNORECASE)


def _clean_date(raw: str) -> str:
    return _TIME_SUFFIX.sub("", raw.strip()).strip()


def _try_date(value: str, strptime_format: str) -> dt.date | None:
    try:
        parsed = dt.datetime.strptime(value, strptime_format).date()
    except ValueError:
        return None
    latest = dt.date.today() + dt.timedelta(days=366)
    return parsed if dt.date(MIN_YEAR, 1, 1) <= parsed <= latest else None


def _choose_date_format(samples: list[str], requested: str, warnings: list[str]) -> str:
    """Return the friendly name of the date format to use."""
    if requested and requested.lower() != "auto":
        for name in _STRPTIME:
            if name.lower() == requested.strip().lower():
                return name
        raise ImportFormatError(
            f"Unknown date_format '{requested}'. Use 'auto' or one of: {', '.join(_STRPTIME)}."
        )
    if not samples:
        raise ImportFormatError("No dates found in the file.")

    scores = {name: sum(_try_date(s, fmt) is not None for s in samples) for name, fmt in DATE_FORMATS}
    best_name = max(scores, key=lambda name: scores[name])  # ties -> first in priority order
    if scores[best_name] == 0:
        raise ImportFormatError(
            f"Could not understand the dates (e.g. '{samples[0]}'). "
            "Pick the format with the date_format option."
        )
    twin = _AMBIGUOUS_TWIN.get(best_name)
    if twin and scores[twin] == scores[best_name]:
        warnings.append(
            f"Dates such as '{samples[0]}' could be {best_name} or {twin}. Assumed {best_name}; "
            "set date_format if that is wrong."
        )
    return best_name


_EXPENSE_WORDS = {"dr", "debit", "d", "withdrawal", "expense", "debited"}
_INCOME_WORDS = {"cr", "credit", "c", "deposit", "income", "credited"}


def _normalize_description(text: str) -> str:
    return " ".join(text.lower().split())


def _cell(cells: list[str], index: int | None) -> str:
    if index is None or index >= len(cells):
        return ""
    return cells[index].strip()


def _is_zero_or_blank(raw: str) -> bool:
    if not raw.strip():
        return True
    try:
        return parse_amount(raw) == 0
    except ValueError:
        return False


# ---------------------------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------------------------
def make_hash(date: dt.date, type_: TransactionType, amount: Decimal, description: str, occurrence: int) -> str:
    payload = f"{date.isoformat()}|{type_.value}|{amount:.2f}|{_normalize_description(description)}|{occurrence}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def assign_hashes(rows: list[ParsedRow]) -> None:
    """Give every row a stable fingerprint.

    Two genuinely identical rows on the same day (two coffees at the same price) get different
    occurrence numbers, so both import. Importing the same file again produces the same
    fingerprints, so nothing is added twice.
    """
    seen: Counter[tuple] = Counter()
    for row in rows:
        key = (row.date, row.type, row.amount, _normalize_description(row.description))
        row.dedup_hash = make_hash(row.date, row.type, row.amount, row.description, seen[key])
        seen[key] += 1


# ---------------------------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------------------------
def parse_statement(data: bytes, options: ParseOptions | None = None) -> ParsedStatement:
    options = options or ParseOptions()
    if options.amount_sign not in AMOUNT_SIGNS:
        raise ImportFormatError(f"amount_sign must be one of: {', '.join(AMOUNT_SIGNS)}.")

    text = decode_text(data)
    delimiter = detect_delimiter(text)
    table = _read_table(text, delimiter)
    header_index, cols, header_cells = _find_header(table, options)

    result = ParsedStatement(delimiter=delimiter, header_line=table[header_index][0])

    def name(index: int | None) -> str | None:
        return header_cells[index].strip() if index is not None and index < len(header_cells) else None

    result.mapping = Mapping(
        date=name(cols.date), description=name(cols.description), amount=name(cols.amount),
        debit=name(cols.debit), credit=name(cols.credit), type=name(cols.type),
    )  # fmt: skip

    # Data rows: skip blank rows and footer-like rows (no date and no amount at all).
    candidates: list[tuple[int, list[str]]] = []
    amount_indexes = [i for i in (cols.amount, cols.debit, cols.credit) if i is not None]
    for line, cells in table[header_index + 1 :]:
        if not any(c.strip() for c in cells):
            continue
        has_date = bool(_cell(cells, cols.date))
        has_amount = any(_cell(cells, i) for i in amount_indexes)
        if not has_date and not has_amount:
            continue
        candidates.append((line, cells))
        if len(candidates) > MAX_ROWS:
            raise ImportFormatError(f"Too many rows. The limit is {MAX_ROWS:,} rows per file.")
    result.rows_total = len(candidates)
    if not candidates:
        raise ImportFormatError("The file has a header but no transactions.")

    samples = [_clean_date(_cell(cells, cols.date)) for _line, cells in candidates if _cell(cells, cols.date)]
    result.date_format = _choose_date_format(samples, options.date_format, result.warnings)
    strptime_format = _STRPTIME[result.date_format]

    for line, cells in candidates:
        try:
            result.rows.append(_parse_row(line, cells, cols, options, strptime_format))
        except ValueError as exc:
            result.problems.append(RowProblem(line=line, message=str(exc)))

    assign_hashes(result.rows)
    return result


def _parse_row(line: int, cells: list[str], cols: _Columns, options: ParseOptions, strptime_format: str) -> ParsedRow:
    raw_date = _clean_date(_cell(cells, cols.date))
    if not raw_date:
        raise ValueError("Missing date")
    date = _try_date(raw_date, strptime_format)
    if date is None:
        raise ValueError(f"Cannot read date '{raw_date}' (expected {_format_name(strptime_format)})")

    if cols.amount is not None:
        raw_amount = _cell(cells, cols.amount)
        if not raw_amount:
            raise ValueError("Missing amount")
        signed = parse_amount(raw_amount)
        if signed == 0:
            raise ValueError("Amount is zero")
        if cols.type is not None:
            word = _cell(cells, cols.type).lower().strip(". ")
            if word in _EXPENSE_WORDS:
                type_ = TransactionType.EXPENSE
            elif word in _INCOME_WORDS:
                type_ = TransactionType.INCOME
            else:
                raise ValueError(f"Cannot tell if '{_cell(cells, cols.type)}' is a debit or a credit")
        else:
            expense_when_negative = options.amount_sign == "negative_is_expense"
            is_expense = (signed < 0) == expense_when_negative
            type_ = TransactionType.EXPENSE if is_expense else TransactionType.INCOME
        amount = abs(signed)
    else:
        raw_debit, raw_credit = _cell(cells, cols.debit), _cell(cells, cols.credit)
        has_debit = not _is_zero_or_blank(raw_debit)
        has_credit = not _is_zero_or_blank(raw_credit)
        if has_debit and has_credit:
            raise ValueError("Both debit and credit have an amount")
        if not has_debit and not has_credit:
            raise ValueError("Missing amount")
        if has_debit:
            type_, amount = TransactionType.EXPENSE, abs(parse_amount(raw_debit))
        else:
            type_, amount = TransactionType.INCOME, abs(parse_amount(raw_credit))

    description = " ".join(_cell(cells, cols.description).split())[:MAX_DESCRIPTION]
    return ParsedRow(line=line, date=date, type=type_, amount=amount, description=description)


def _format_name(strptime_format: str) -> str:
    return next((name for name, fmt in DATE_FORMATS if fmt == strptime_format), strptime_format)
