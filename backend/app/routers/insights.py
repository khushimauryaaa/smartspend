"""Spending insights: monthly summary and multi-month trends."""

import datetime as dt
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import insights as calc
from app.database import get_db
from app.deps import get_current_user
from app.models import Category, Transaction, TransactionType, User
from app.routers.budgets import list_budgets
from app.schemas import (
    BudgetAlert,
    CategorySpend,
    InsightsSummary,
    MonthTrend,
    PeriodComparison,
    RecurringItem,
    TopExpense,
    UnusualSpend,
)

router = APIRouter(prefix="/insights", tags=["insights"])

EXPENSE, INCOME = TransactionType.EXPENSE, TransactionType.INCOME
RECURRING_LOOKBACK_MONTHS = 5  # plus the selected month = 6 months of history
UNUSUAL_LOOKBACK_MONTHS = 3
BUDGET_WARNING_PERCENT = 80.0
UNCATEGORIZED = "Uncategorized"


def _totals(db: Session, user: User, start: dt.date, end: dt.date) -> tuple[Decimal, Decimal, int]:
    rows = db.execute(
        select(Transaction.type, func.sum(Transaction.amount), func.count())
        .where(Transaction.user_id == user.id, Transaction.date >= start, Transaction.date < end)
        .group_by(Transaction.type)
    ).all()
    sums = {t: calc.money(total) for t, total, _n in rows}
    return sums.get(INCOME, Decimal("0.00")), sums.get(EXPENSE, Decimal("0.00")), sum(n for _t, _s, n in rows)


def _expense_by_category(db: Session, user: User, start: dt.date, end: dt.date) -> dict[int | None, Decimal]:
    rows = db.execute(
        select(Transaction.category_id, func.sum(Transaction.amount))
        .where(
            Transaction.user_id == user.id,
            Transaction.type == EXPENSE,
            Transaction.date >= start,
            Transaction.date < end,
        )
        .group_by(Transaction.category_id)
    ).all()
    return {cid: calc.money(total) for cid, total in rows}


@router.get("/summary", response_model=InsightsSummary)
def summary(
    month: dt.date | None = Query(default=None, description="Any day in the month (default: this month)"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> InsightsSummary:
    """Everything about one month: totals, where the money went, what changed and what to watch."""
    today = dt.date.today()
    start = calc.month_start(month or today)
    end = calc.add_months(start, 1)
    previous_start = calc.add_months(start, -1)
    names = {c.id: c.name for c in db.scalars(select(Category).where(Category.user_id == user.id))}

    income, expense, count = _totals(db, user, start, end)
    previous_income, previous_expense, _ = _totals(db, user, previous_start, start)

    # Where the money went, compared with last month.
    current = _expense_by_category(db, user, start, end)
    previous = _expense_by_category(db, user, previous_start, start)
    by_category = [
        CategorySpend(
            category_id=cid,
            category_name=names.get(cid, UNCATEGORIZED),
            amount=amount,
            percent_of_expense=round(float(amount / expense * 100), 1) if expense else 0.0,
            previous_amount=previous.get(cid, Decimal("0.00")),
            change_pct=calc.pct_change(amount, previous.get(cid, Decimal("0.00"))),
        )
        for cid, amount in sorted(current.items(), key=lambda item: item[1], reverse=True)
    ]

    top = db.scalars(
        select(Transaction)
        .where(Transaction.user_id == user.id, Transaction.type == EXPENSE, Transaction.date >= start, Transaction.date < end)
        .order_by(Transaction.amount.desc(), Transaction.id)
        .limit(5)
    ).all()

    # Pace of spending.
    if start == calc.month_start(today):
        days_elapsed = today.day
    elif start < today:
        days_elapsed = (end - start).days
    else:
        days_elapsed = 0
    daily_average = calc.money(expense / days_elapsed) if days_elapsed else None
    projected = calc.money(expense / days_elapsed * (end - start).days) if start == calc.month_start(today) else None

    # Budgets at 80% or more.
    alerts = [
        BudgetAlert(
            category_id=b.category_id,
            category_name=b.category_name,
            limit_amount=b.limit_amount,
            spent=b.spent,
            percent_used=b.percent_used,
            level="over" if b.over_budget else "warning",
        )
        for b in list_budgets(month=start, db=db, user=user)
        if b.percent_used >= BUDGET_WARNING_PERCENT
    ]
    alerts.sort(key=lambda a: a.percent_used, reverse=True)

    # Subscriptions and other repeating charges, over the last 6 months.
    history_start = calc.add_months(start, -RECURRING_LOOKBACK_MONTHS)
    history = db.execute(
        select(Transaction.description, Transaction.amount, Transaction.date).where(
            Transaction.user_id == user.id, Transaction.type == EXPENSE, Transaction.date >= history_start, Transaction.date < end
        )
    ).all()
    recurring = [
        RecurringItem(description=d, amount=a, months_seen=n, last_date=last)
        for d, a, n, last in calc.detect_recurring([(d, Decimal(str(a)), day) for d, a, day in history])
    ]

    # Categories that are far above their usual level.
    usual: dict[int | None, list[Decimal]] = defaultdict(list)
    for back in range(1, UNUSUAL_LOOKBACK_MONTHS + 1):
        first = calc.add_months(start, -back)
        for cid, amount in _expense_by_category(db, user, first, calc.add_months(first, 1)).items():
            usual[cid].append(amount)
    unusual = []
    for cid, amount in current.items():
        past = usual.get(cid, [])
        if len(past) < 2:
            continue  # not enough history to call anything unusual
        average = calc.money(sum(past) / len(past))
        if amount > average * Decimal(str(calc.UNUSUAL_RATIO)) and amount - average >= calc.UNUSUAL_MIN_DIFFERENCE:
            unusual.append(
                UnusualSpend(
                    category_id=cid,
                    category_name=names.get(cid, UNCATEGORIZED),
                    amount=amount,
                    usual_amount=average,
                    ratio=round(float(amount / average), 2),
                )
            )
    unusual.sort(key=lambda u: u.ratio, reverse=True)

    net = income - expense
    return InsightsSummary(
        month=start,
        income=income,
        expense=expense,
        net=net,
        savings_rate=round(float(net / income * 100), 1) if income else None,
        transactions=count,
        comparison=PeriodComparison(
            previous_income=previous_income,
            previous_expense=previous_expense,
            income_change_pct=calc.pct_change(income, previous_income),
            expense_change_pct=calc.pct_change(expense, previous_expense),
        ),
        daily_average_expense=daily_average,
        projected_expense=projected,
        by_category=by_category,
        top_expenses=[
            TopExpense(
                id=t.id, date=t.date, description=t.description, amount=t.amount, category_name=names.get(t.category_id)
            )
            for t in top
        ],
        budget_alerts=alerts,
        recurring=recurring,
        unusual_spending=unusual,
    )


@router.get("/trends", response_model=list[MonthTrend])
def trends(
    months: int = Query(default=6, ge=1, le=24, description="How many months to show, ending with this month"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[MonthTrend]:
    """Income, expense and net for each of the last N months, oldest first (zeros for empty months)."""
    last = calc.month_start(dt.date.today())
    first = calc.add_months(last, -(months - 1))
    rows = db.execute(
        select(Transaction.date, Transaction.type, Transaction.amount).where(
            Transaction.user_id == user.id, Transaction.date >= first, Transaction.date < calc.add_months(last, 1)
        )
    ).all()
    income: dict[dt.date, Decimal] = defaultdict(Decimal)
    expense: dict[dt.date, Decimal] = defaultdict(Decimal)
    for day, type_, amount in rows:
        (income if type_ == INCOME else expense)[calc.month_start(day)] += Decimal(str(amount))

    result = []
    for offset in range(months):
        month = calc.add_months(first, offset)
        i, e = calc.money(income[month]), calc.money(expense[month])
        result.append(MonthTrend(month=month, income=i, expense=e, net=i - e))
    return result
