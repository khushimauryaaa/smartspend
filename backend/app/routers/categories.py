from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, get_owned_category
from app.models import Category, TransactionType, User
from app.schemas import CategoryCreate, CategoryOut, CategoryUpdate

router = APIRouter(prefix="/categories", tags=["categories"])

_DUPLICATE = "You already have a category with that name and type"


def _name_taken(db: Session, user: User, name: str, type_: TransactionType, exclude_id: int | None = None) -> bool:
    stmt = select(Category.id).where(Category.user_id == user.id, Category.name == name, Category.type == type_)
    if exclude_id is not None:
        stmt = stmt.where(Category.id != exclude_id)
    return db.scalar(stmt) is not None


@router.get("", response_model=list[CategoryOut])
def list_categories(
    type: TransactionType | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Category]:
    stmt = select(Category).where(Category.user_id == user.id).order_by(Category.type, Category.name)
    if type is not None:
        stmt = stmt.where(Category.type == type)
    return list(db.scalars(stmt))


@router.post("", response_model=CategoryOut, status_code=status.HTTP_201_CREATED)
def create_category(
    payload: CategoryCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Category:
    if _name_taken(db, user, payload.name, payload.type):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=_DUPLICATE)
    category = Category(user_id=user.id, name=payload.name, type=payload.type, color=payload.color)
    db.add(category)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail=_DUPLICATE)
    return category


@router.patch("/{category_id}", response_model=CategoryOut)
def update_category(
    category_id: int,
    payload: CategoryUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Category:
    """Rename or recolor a category. The type cannot change, since transactions depend on it."""
    category = get_owned_category(db, user, category_id)
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "name" in changes and _name_taken(db, user, changes["name"], category.type, exclude_id=category.id):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=_DUPLICATE)
    for field, value in changes.items():
        setattr(category, field, value)
    db.commit()
    return category


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(
    category_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    """Delete a category. Its transactions are kept and become uncategorized."""
    category = get_owned_category(db, user, category_id)
    db.delete(category)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
