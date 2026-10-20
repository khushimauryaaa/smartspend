from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    Budget,
    Category,
    Transaction,
    TransactionSource,
    TransactionType,
    User,
)


def make_user(db, email="asha@example.com") -> User:
    user = User(email=email, password_hash="hashed")
    db.add(user)
    db.commit()
    return user


def make_transaction(db, user, **overrides) -> Transaction:
    fields = dict(
        user_id=user.id,
        amount=Decimal("250.50"),
        type=TransactionType.EXPENSE,
        description="Swiggy order",
        date=date(2026, 10, 1),
    )
    fields.update(overrides)
    txn = Transaction(**fields)
    db.add(txn)
    db.commit()
    return txn


def test_amount_keeps_exact_decimal_precision(db):
    user = make_user(db)
    txn = make_transaction(db, user, amount=Decimal("0.10"))
    db.expire_all()
    stored = db.get(Transaction, txn.id)
    assert stored.amount == Decimal("0.10")
    assert stored.source == TransactionSource.MANUAL


def test_email_must_be_unique(db):
    make_user(db, "same@example.com")
    db.add(User(email="same@example.com", password_hash="x"))
    with pytest.raises(IntegrityError):
        db.commit()


def test_amount_must_be_positive(db):
    user = make_user(db)
    db.add(
        Transaction(
            user_id=user.id,
            amount=Decimal("-5"),
            type=TransactionType.EXPENSE,
            date=date(2026, 10, 1),
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()


def test_duplicate_import_rows_are_rejected(db):
    user = make_user(db)
    make_transaction(db, user, dedup_hash="abc123", source=TransactionSource.IMPORT)
    db.add(
        Transaction(
            user_id=user.id,
            amount=Decimal("250.50"),
            type=TransactionType.EXPENSE,
            date=date(2026, 10, 1),
            dedup_hash="abc123",
            source=TransactionSource.IMPORT,
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()


def test_manual_transactions_without_hash_do_not_conflict(db):
    user = make_user(db)
    make_transaction(db, user)
    make_transaction(db, user)
    count = len(db.scalars(select(Transaction)).all())
    assert count == 2


def test_same_dedup_hash_is_allowed_for_different_users(db):
    first = make_user(db, "a@example.com")
    second = make_user(db, "b@example.com")
    make_transaction(db, first, dedup_hash="same")
    make_transaction(db, second, dedup_hash="same")


def test_deleting_category_keeps_transaction_uncategorized(db):
    user = make_user(db)
    food = Category(user_id=user.id, name="Food", type=TransactionType.EXPENSE)
    db.add(food)
    db.commit()
    txn = make_transaction(db, user, category_id=food.id)

    db.delete(food)
    db.commit()
    db.expire_all()

    assert db.get(Transaction, txn.id).category_id is None


def test_deleting_user_removes_their_data(db):
    user = make_user(db)
    food = Category(user_id=user.id, name="Food", type=TransactionType.EXPENSE)
    db.add(food)
    db.commit()
    make_transaction(db, user, category_id=food.id)
    db.add(Budget(user_id=user.id, category_id=food.id, month=date(2026, 10, 1), limit_amount=Decimal("5000")))
    db.commit()

    db.delete(user)
    db.commit()

    assert db.scalars(select(Transaction)).all() == []
    assert db.scalars(select(Category)).all() == []
    assert db.scalars(select(Budget)).all() == []


def test_one_budget_per_category_per_month(db):
    user = make_user(db)
    food = Category(user_id=user.id, name="Food", type=TransactionType.EXPENSE)
    db.add(food)
    db.commit()
    db.add(Budget(user_id=user.id, category_id=food.id, month=date(2026, 10, 1), limit_amount=Decimal("5000")))
    db.commit()
    db.add(Budget(user_id=user.id, category_id=food.id, month=date(2026, 10, 1), limit_amount=Decimal("6000")))
    with pytest.raises(IntegrityError):
        db.commit()
