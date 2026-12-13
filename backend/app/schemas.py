"""Pydantic schemas (request and response bodies)."""

import datetime as dt
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints
from typing import Annotated

from app.models import TransactionSource, TransactionType

# Money: positive, at most 12 digits in total with 2 decimal places (matches Numeric(12, 2)).
Money = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- auth ----------
class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=120)


class UserOut(ORMModel):
    id: int
    email: EmailStr
    full_name: str | None


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


# ---------- categories ----------
class CategoryCreate(BaseModel):
    name: Name
    type: TransactionType
    color: HexColor = "#0d9488"


class CategoryUpdate(BaseModel):
    name: Name | None = None
    color: HexColor | None = None


class CategoryOut(ORMModel):
    id: int
    name: str
    type: TransactionType
    color: str


# ---------- transactions ----------
class TransactionCreate(BaseModel):
    amount: Money
    type: TransactionType
    category_id: int | None = None
    description: str = Field(default="", max_length=255)
    date: dt.date


class TransactionUpdate(BaseModel):
    amount: Money | None = None
    type: TransactionType | None = None
    category_id: int | None = None
    description: str | None = Field(default=None, max_length=255)
    date: dt.date | None = None


class TransactionOut(ORMModel):
    id: int
    amount: Decimal
    type: TransactionType
    category_id: int | None
    description: str
    date: dt.date
    source: TransactionSource
    created_at: dt.datetime


class TransactionPage(BaseModel):
    items: list[TransactionOut]
    total: int
    page: int
    page_size: int


# ---------- budgets ----------
class BudgetUpsert(BaseModel):
    category_id: int
    month: dt.date  # any day in the month; stored as the first day
    limit_amount: Money


class BudgetOut(ORMModel):
    id: int
    category_id: int
    month: dt.date
    limit_amount: Decimal


class BudgetStatus(BaseModel):
    id: int
    category_id: int
    category_name: str
    month: dt.date
    limit_amount: Decimal
    spent: Decimal
    remaining: Decimal
    percent_used: float
    over_budget: bool


# ---------- statement import ----------
class ColumnMapping(BaseModel):
    """The columns of the uploaded file that were used (names as written in its header)."""

    date: str | None = None
    description: str | None = None
    amount: str | None = None
    debit: str | None = None
    credit: str | None = None
    type: str | None = None


class PreviewRow(BaseModel):
    line: int
    date: dt.date
    type: TransactionType
    amount: Decimal
    description: str
    duplicate: bool  # already imported earlier, will be skipped


class RowError(BaseModel):
    line: int
    message: str


class ImportPreview(BaseModel):
    filename: str
    delimiter: str
    header_line: int
    date_format: str
    mapping: ColumnMapping
    rows_total: int
    rows_new: int
    rows_duplicate: int
    rows_invalid: int
    new_income_total: Decimal
    new_expense_total: Decimal
    sample: list[PreviewRow]  # first rows of the file, to eyeball that columns were read correctly
    errors: list[RowError]  # at most 50
    warnings: list[str]


class ImportResult(BaseModel):
    batch_id: int | None  # null when nothing new was imported
    filename: str
    rows_total: int
    imported: int
    skipped_duplicates: int
    skipped_invalid: int
    errors: list[RowError]
    warnings: list[str]


class ImportBatchOut(ORMModel):
    id: int
    filename: str
    rows_total: int
    rows_imported: int
    rows_skipped: int
    created_at: dt.datetime


class ImportUndoResult(BaseModel):
    batch_id: int
    deleted: int
