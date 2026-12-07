"""Categories every new user starts with."""

from app.models import TransactionType

DEFAULT_CATEGORIES: list[tuple[str, TransactionType, str]] = [
    ("Food & Dining", TransactionType.EXPENSE, "#f97316"),
    ("Transport", TransactionType.EXPENSE, "#3b82f6"),
    ("Shopping", TransactionType.EXPENSE, "#ec4899"),
    ("Bills & Utilities", TransactionType.EXPENSE, "#eab308"),
    ("Entertainment", TransactionType.EXPENSE, "#8b5cf6"),
    ("Health", TransactionType.EXPENSE, "#ef4444"),
    ("Other", TransactionType.EXPENSE, "#64748b"),
    ("Salary", TransactionType.INCOME, "#10b981"),
    ("Freelance", TransactionType.INCOME, "#14b8a6"),
    ("Other", TransactionType.INCOME, "#64748b"),
]
