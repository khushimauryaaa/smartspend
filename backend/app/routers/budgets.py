import datetime as dt
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, get_owned_category
from app.models import Budget, Category, Transaction, TransactionType, User
from app.schemas import BudgetOut, BudgetStatus, BudgetUpsert

router = APIRouter(prefix="/budgets", tags=["budgets"])

CENT = Decimal("0.01")


def month_start(day: dt.date) -> dt.date:
    return day.replace(day=1)


def next_month(first_of_month: dt.date) -> dt.date:
    if first_of_month.month == 12:
        return dt.date(first_of_month.year + 1, 1, 1)
    return dt.date(first_of_month.year, first_of_month.month + 1, 1)


@router.put("", response_model=BudgetOut)
def set_budget(
    payload: BudgetUpsert, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Budget:
    """Create or update the budget for an expense category in a month."""
    category = get_owned_category(db, user, payload.category_id)
    if category.type != TransactionType.EXPENSE:
        raise HTTPException(422, detail="Budgets can only be set on expense categories")

    month = month_start(payload.month)
    budget = db.scalar(
        select(Budget).where(Budget.user_id == user.id, Budget.category_id == category.id, Budget.month == month)
    )
    if budget is None:
        budget = Budget(user_id=user.id, category_id=category.id, month=month, limit_amount=payload.limit_amount)
        db.add(budget)
    else:
        budget.limit_amount = payload.limit_amount
    db.commit()
    db.refresh(budget)
    return budget


@router.get("", response_model=list[BudgetStatus])
def list_budgets(
    month: dt.date | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[BudgetStatus]:
    """Budgets for a month (default: the current month) with how much has been spent so far."""
    start = month_start(month or dt.date.today())
    end = next_month(start)

    budgets = db.execute(
        select(Budget, Category.name)
        .join(Category, Category.id == Budget.category_id)
        .where(Budget.user_id == user.id, Budget.month == start)
        .order_by(Category.name)
    ).all()

    spent_rows = db.execute(
        select(Transaction.category_id, func.sum(Transaction.amount))
        .where(
            Transaction.user_id == user.id,
            Transaction.type == TransactionType.EXPENSE,
            Transaction.date >= start,
            Transaction.date < end,
        )
        .group_by(Transaction.category_id)
    ).all()
    spent_by_category = {cid: Decimal(str(total)).quantize(CENT) for cid, total in spent_rows}

    result = []
    for budget, category_name in budgets:
        spent = spent_by_category.get(budget.category_id, Decimal("0.00"))
        limit = budget.limit_amount
        result.append(
            BudgetStatus(
                id=budget.id,
                category_id=budget.category_id,
                category_name=category_name,
                month=budget.month,
                limit_amount=limit,
                spent=spent,
                remaining=limit - spent,
                percent_used=round(float(spent / limit * 100), 1),
                over_budget=spent > limit,
            )
        )
    return result


@router.delete("/{budget_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_budget(budget_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    budget = db.get(Budget, budget_id)
    if budget is None or budget.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Budget not found")
    db.delete(budget)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
