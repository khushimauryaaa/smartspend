"""Ask for a category suggestion, or categorize all uncategorized transactions in one go."""

from collections import Counter

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.categorizer import Categorizer
from app.database import get_db
from app.deps import get_current_user
from app.models import Transaction, User
from app.schemas import ApplyChange, ApplyResult, SuggestRequest, SuggestResponse, SuggestionOut

router = APIRouter(prefix="/categorization", tags=["categorization"])

MAX_APPLY = 10_000
CHANGES_SHOWN = 20


@router.post("/suggest", response_model=SuggestResponse)
def suggest(
    payload: SuggestRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> SuggestResponse:
    """Which category would this description get, and why (rule, keyword or learned model)?"""
    suggestion = Categorizer.from_db(db, user).suggest(payload.description, payload.type)
    return SuggestResponse(suggestion=SuggestionOut(**vars(suggestion)) if suggestion else None)


@router.post("/apply", response_model=ApplyResult)
def apply(dry_run: bool = False, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ApplyResult:
    """Categorize your uncategorized transactions. Existing categories are never changed.

    Use `dry_run=true` to see what would happen without saving.
    """
    categorizer = Categorizer.from_db(db, user)
    pending = db.scalars(
        select(Transaction)
        .where(Transaction.user_id == user.id, Transaction.category_id.is_(None))
        .order_by(Transaction.date.desc(), Transaction.id.desc())
        .limit(MAX_APPLY)
    ).all()

    methods: Counter[str] = Counter()
    changes: list[ApplyChange] = []
    for txn in pending:
        suggestion = categorizer.suggest(txn.description, txn.type)
        if suggestion is None:
            continue
        methods[suggestion.method] += 1
        if len(changes) < CHANGES_SHOWN:
            changes.append(
                ApplyChange(
                    transaction_id=txn.id,
                    description=txn.description,
                    category_id=suggestion.category_id,
                    category_name=suggestion.category_name,
                    method=suggestion.method,
                )
            )
        if not dry_run:
            txn.category_id = suggestion.category_id
    if not dry_run:
        db.commit()

    categorized = sum(methods.values())
    return ApplyResult(
        dry_run=dry_run,
        examined=len(pending),
        categorized=categorized,
        unmatched=len(pending) - categorized,
        by_method=dict(methods),
        changes=changes,
    )
