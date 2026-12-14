"""Pure helpers for the insights endpoints (no database access)."""

import datetime as dt
import statistics
from collections import defaultdict
from decimal import Decimal

from app.categorizer import normalize_for_model

CENT = Decimal("0.01")
RECURRING_MIN_MONTHS = 3
RECURRING_TOLERANCE = Decimal("0.10")  # amounts within 10% of the typical amount
UNUSUAL_RATIO = 1.5
UNUSUAL_MIN_DIFFERENCE = Decimal("100")


def money(value: Decimal | int | float | None) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT)


def month_start(day: dt.date) -> dt.date:
    return day.replace(day=1)


def add_months(first_of_month: dt.date, months: int) -> dt.date:
    index = first_of_month.year * 12 + (first_of_month.month - 1) + months
    return dt.date(index // 12, index % 12 + 1, 1)


def pct_change(current: Decimal, previous: Decimal) -> float | None:
    """Percent change from previous to current, or None when there is no baseline."""
    if previous == 0:
        return None
    return round(float((current - previous) / previous * 100), 1)


def detect_recurring(rows: list[tuple[str, Decimal, dt.date]]) -> list[tuple[str, Decimal, int, dt.date]]:
    """Find expenses that repeat monthly (subscriptions, rent, EMIs).

    A group is recurring when, in at least three different months, there is a charge with the same
    merchant text and an amount within 10% of the typical amount. Returns
    (description, typical amount, months seen, last date), biggest first.
    """
    groups: dict[str, list[tuple[str, Decimal, dt.date]]] = defaultdict(list)
    for description, amount, date in rows:
        key = normalize_for_model(description)
        if key:
            groups[key].append((description, amount, date))

    found = []
    for items in groups.values():
        typical = statistics.median(amount for _d, amount, _dt in items)
        close = [it for it in items if abs(it[1] - typical) <= typical * RECURRING_TOLERANCE]
        months = {(it[2].year, it[2].month) for it in close}
        if len(months) >= RECURRING_MIN_MONTHS:
            latest = max(close, key=lambda it: it[2])
            found.append((latest[0], money(typical), len(months), latest[2]))
    return sorted(found, key=lambda item: item[1], reverse=True)
