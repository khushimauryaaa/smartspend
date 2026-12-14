"""Keyword rules: "if the description contains X, use category Y"."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.categorizer import normalize_text
from app.database import get_db
from app.deps import get_current_user, get_owned_category
from app.models import CategoryRule, User
from app.schemas import RuleCreate, RuleOut

router = APIRouter(prefix="/rules", tags=["categorization"])


@router.get("", response_model=list[RuleOut])
def list_rules(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[CategoryRule]:
    return list(db.scalars(select(CategoryRule).where(CategoryRule.user_id == user.id).order_by(CategoryRule.keyword)))


@router.post("", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
def create_rule(
    payload: RuleCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> CategoryRule:
    """Create a rule. Your rules always win over the built-in keywords and the learned model."""
    category = get_owned_category(db, user, payload.category_id)
    keyword = normalize_text(payload.keyword)
    if len(keyword) < 2:
        raise HTTPException(422, detail="Keyword must contain at least 2 letters or digits")
    rule = CategoryRule(user_id=user.id, category_id=category.id, keyword=keyword)
    db.add(rule)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"A rule for '{keyword}' already exists") from exc
    db.refresh(rule)
    return rule


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(rule_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    rule = db.get(CategoryRule, rule_id)
    if rule is None or rule.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Rule not found")
    db.delete(rule)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
