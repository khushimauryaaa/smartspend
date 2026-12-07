import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, get_owned_category
from app.models import Transaction, TransactionType, User
from app.schemas import TransactionCreate, TransactionOut, TransactionPage, TransactionUpdate

router = APIRouter(prefix="/transactions", tags=["transactions"])


def _check_category(db: Session, user: User, category_id: int | None, type_: TransactionType) -> None:
    """The category must belong to the user and match the transaction type."""
    if category_id is None:
        return
    category = get_owned_category(db, user, category_id)
    if category.type != type_:
        raise HTTPException(
            422,
            detail=f"A {category.type.value} category cannot be used for a {type_.value} transaction",
        )


def _get_owned_transaction(db: Session, user: User, transaction_id: int) -> Transaction:
    txn = db.get(Transaction, transaction_id)
    if txn is None or txn.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Transaction not found")
    return txn


@router.post("", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
def create_transaction(
    payload: TransactionCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Transaction:
    _check_category(db, user, payload.category_id, payload.type)
    txn = Transaction(user_id=user.id, **payload.model_dump())
    db.add(txn)
    db.commit()
    db.refresh(txn)  # return what the database stored (exact decimals, created_at)
    return txn


@router.get("", response_model=TransactionPage)
def list_transactions(
    tx_type: TransactionType | None = Query(default=None, alias="type"),
    category_id: int | None = None,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    q: str | None = Query(default=None, max_length=100, description="Search in the description"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TransactionPage:
    """List your transactions, newest first, with filters and pagination."""
    stmt = select(Transaction).where(Transaction.user_id == user.id)
    if tx_type is not None:
        stmt = stmt.where(Transaction.type == tx_type)
    if category_id is not None:
        stmt = stmt.where(Transaction.category_id == category_id)
    if date_from is not None:
        stmt = stmt.where(Transaction.date >= date_from)
    if date_to is not None:
        stmt = stmt.where(Transaction.date <= date_to)
    if q:
        stmt = stmt.where(Transaction.description.icontains(q, autoescape=True))

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = db.scalars(
        stmt.order_by(Transaction.date.desc(), Transaction.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return TransactionPage(items=list(items), total=total, page=page, page_size=page_size)


@router.get("/{transaction_id}", response_model=TransactionOut)
def get_transaction(
    transaction_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Transaction:
    return _get_owned_transaction(db, user, transaction_id)


@router.patch("/{transaction_id}", response_model=TransactionOut)
def update_transaction(
    transaction_id: int,
    payload: TransactionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Transaction:
    """Partially update a transaction. Send `category_id: null` to clear the category."""
    txn = _get_owned_transaction(db, user, transaction_id)
    changes = payload.model_dump(exclude_unset=True)
    # Only category_id may be set to null on purpose; null for other fields means "unchanged".
    changes = {k: v for k, v in changes.items() if v is not None or k == "category_id"}

    new_type = changes.get("type", txn.type)
    new_category_id = changes.get("category_id", txn.category_id)
    _check_category(db, user, new_category_id, new_type)

    for field, value in changes.items():
        setattr(txn, field, value)
    db.commit()
    db.refresh(txn)
    return txn


@router.delete("/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_transaction(
    transaction_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    txn = _get_owned_transaction(db, user, transaction_id)
    db.delete(txn)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
