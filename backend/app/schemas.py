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
