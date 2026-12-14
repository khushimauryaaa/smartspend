"""Automatic categorization of transactions from their description.

Three layers, tried in order, so the result is always explainable:

1. **rule**    - a keyword the user created ("swiggy" -> Food & Dining). Longest keyword wins.
2. **keyword** - a built-in list of common Indian and global merchants.
3. **model**   - a small text classifier (TF-IDF character n-grams + logistic regression) trained
                 on the user's own already-categorized transactions. Used only when it is confident.

The model is trained on demand from the database instead of being stored, so there is no pickle file
to secure or invalidate, and it always reflects the user's latest corrections. Training on a few
thousand short strings takes milliseconds.

The class takes plain data (no database session), which keeps it easy to unit test.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import TransactionType

MODEL_MIN_CONFIDENCE = 0.6
MODEL_MIN_SAMPLES = 15
MODEL_MIN_CLASSES = 2
MAX_TRAINING_SAMPLES = 5000

# Built-in keywords per (category name, type). Only used if the user still has such a category.
EXPENSE, INCOME = TransactionType.EXPENSE, TransactionType.INCOME
BUILTIN_KEYWORDS: dict[tuple[str, TransactionType], list[str]] = {
    ("Food & Dining", EXPENSE): [
        "swiggy", "zomato", "restaurant", "cafe", "coffee", "starbucks", "dominos", "pizza", "mcdonald",
        "kfc", "burger", "bakery", "bigbasket", "blinkit", "zepto", "instamart", "grocery", "supermarket",
        "dmart", "food",
    ],
    ("Transport", EXPENSE): [
        "uber", "ola", "rapido", "metro", "irctc", "railway", "fuel", "petrol", "diesel", "indian oil",
        "hpcl", "bpcl", "fastag", "parking", "air india", "indigo", "redbus", "makemytrip", "cab",
    ],
    ("Shopping", EXPENSE): [
        "amazon", "flipkart", "myntra", "ajio", "meesho", "nykaa", "ikea", "decathlon", "croma",
        "reliance digital", "lifestyle",
    ],
    ("Bills & Utilities", EXPENSE): [
        "electricity", "water bill", "gas bill", "broadband", "airtel", "jio", "vodafone", "bsnl",
        "recharge", "postpaid", "prepaid", "insurance", "rent", "emi", "lic",
    ],
    ("Entertainment", EXPENSE): [
        "netflix", "spotify", "prime video", "hotstar", "pvr", "inox", "bookmyshow", "youtube premium",
        "cinema", "steam",
    ],
    ("Health", EXPENSE): [
        "pharmacy", "apollo", "1mg", "pharmeasy", "hospital", "clinic", "doctor", "diagnostic",
        "medplus", "dental", "cult fit",
    ],
    ("Salary", INCOME): ["salary", "payroll"],
    ("Freelance", INCOME): ["freelance", "consulting", "invoice"],
    ("Other", INCOME): ["interest", "refund", "cashback", "dividend"],
}  # fmt: skip


def normalize_text(value: str) -> str:
    """Lowercase, turn punctuation into spaces, collapse whitespace."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.lower()).split())


def normalize_for_model(value: str) -> str:
    """Like normalize_text but also drops digits (reference numbers carry no meaning)."""
    return " ".join(re.sub(r"[^a-z]+", " ", value.lower()).split())


def keyword_matches(text: str, keyword: str) -> bool:
    """Both arguments are normalized. Short keywords must match whole words ("ola" is not "Hubert")."""
    if not keyword:
        return False
    if len(keyword) >= 5:
        return keyword in text
    return f" {keyword} " in f" {text} "


@dataclass(frozen=True)
class Suggestion:
    category_id: int
    category_name: str
    method: str  # "rule" | "keyword" | "model"
    confidence: float
    matched: str | None = None  # the keyword that matched, for rule/keyword


def _train(samples: list[tuple[str, int]]):
    """Fit a text classifier, or return None when there is not enough data to be useful."""
    cleaned = [(normalize_for_model(text), cid) for text, cid in samples]
    cleaned = [(text, cid) for text, cid in cleaned if text]
    if len(cleaned) < MODEL_MIN_SAMPLES or len({cid for _t, cid in cleaned}) < MODEL_MIN_CLASSES:
        return None
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    pipeline = make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True),
        LogisticRegression(max_iter=1000),
    )
    pipeline.fit([t for t, _c in cleaned], [c for _t, c in cleaned])
    return pipeline


class Categorizer:
    def __init__(
        self,
        categories: dict[int, tuple[str, TransactionType]],
        rules: list[tuple[str, int]],
        training: list[tuple[str, TransactionType, int]],
    ):
        """
        categories: id -> (name, type) for the user's categories
        rules:      (keyword, category_id) pairs the user created
        training:   (description, type, category_id) of the user's categorized transactions
        """
        self.categories = categories
        self._by_name = {(name, type_): cid for cid, (name, type_) in categories.items()}
        normalized = [(normalize_text(k), cid) for k, cid in rules if cid in categories]
        self._rules = sorted((r for r in normalized if r[0]), key=lambda r: -len(r[0]))  # most specific first
        self._training = training
        self._models: dict[TransactionType, object | None] = {}
        self._cache: dict[tuple[str, TransactionType], Suggestion | None] = {}

    @classmethod
    def from_db(cls, db, user) -> Categorizer:
        from sqlalchemy import select

        from app.models import Category, CategoryRule, Transaction

        categories = {c.id: (c.name, c.type) for c in db.scalars(select(Category).where(Category.user_id == user.id))}
        rules = [(r.keyword, r.category_id) for r in db.scalars(select(CategoryRule).where(CategoryRule.user_id == user.id))]
        training = db.execute(
            select(Transaction.description, Transaction.type, Transaction.category_id)
            .where(Transaction.user_id == user.id, Transaction.category_id.is_not(None), Transaction.description != "")
            .order_by(Transaction.date.desc(), Transaction.id.desc())
            .limit(MAX_TRAINING_SAMPLES)
        ).all()
        return cls(categories, rules, [(d, t, c) for d, t, c in training])

    def _suggestion(self, category_id: int, method: str, confidence: float, matched: str | None = None) -> Suggestion:
        return Suggestion(category_id, self.categories[category_id][0], method, round(confidence, 3), matched)

    def _model(self, type_: TransactionType):
        if type_ not in self._models:
            samples = [
                (text, cid)
                for text, t, cid in self._training
                if t == type_ and cid in self.categories and self.categories[cid][1] == type_
            ]
            self._models[type_] = _train(samples)
        return self._models[type_]

    def suggest(self, description: str, type_: TransactionType) -> Suggestion | None:
        key = (description, type_)
        if key not in self._cache:  # statements repeat merchants a lot
            self._cache[key] = self._suggest(description, type_)
        return self._cache[key]

    def _suggest(self, description: str, type_: TransactionType) -> Suggestion | None:
        text = normalize_text(description)
        if not text:
            return None

        for keyword, category_id in self._rules:
            if self.categories[category_id][1] == type_ and keyword_matches(text, keyword):
                return self._suggestion(category_id, "rule", 1.0, keyword)

        for (name, cat_type), keywords in BUILTIN_KEYWORDS.items():
            category_id = self._by_name.get((name, cat_type))
            if cat_type != type_ or category_id is None:
                continue
            for keyword in keywords:
                if keyword_matches(text, keyword):
                    return self._suggestion(category_id, "keyword", 1.0, keyword)

        model = self._model(type_)
        model_text = normalize_for_model(description)
        if model is not None and model_text:
            probabilities = model.predict_proba([model_text])[0]
            best = int(probabilities.argmax())
            confidence = float(probabilities[best])
            if confidence >= MODEL_MIN_CONFIDENCE:
                return self._suggestion(int(model.classes_[best]), "model", confidence)
        return None
