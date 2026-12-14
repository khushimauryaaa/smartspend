"""Small display helpers (no Streamlit, no network)."""

import datetime as dt
import os
from decimal import Decimal, InvalidOperation

CURRENCY = os.getenv("CURRENCY_SYMBOL", "₹")


def format_money(value, *, signed: bool = False, symbol: str | None = None) -> str:
    """12345678.5 -> '₹1,23,45,678.50' (Indian digit grouping)."""
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    negative = amount < 0
    whole, fraction = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    sign = "-" if negative else ("+" if signed and amount > 0 else "")
    return f"{sign}{CURRENCY if symbol is None else symbol}{whole}.{fraction}"


def format_pct(value: float | None, *, signed: bool = True) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.1f}%" if signed else f"{value:.1f}%"


def month_label(day: dt.date) -> str:
    return day.strftime("%B %Y")


def recent_months(today: dt.date, count: int = 12) -> list[dt.date]:
    """First day of this month and the previous count-1 months, newest first."""
    months = []
    year, month = today.year, today.month
    for _ in range(count):
        months.append(dt.date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return months
