"""Unit tests for the categorizer (rules -> built-in keywords -> learned model)."""

import pytest

from app.categorizer import Categorizer, keyword_matches, normalize_for_model, normalize_text
from app.models import TransactionType as T

CATEGORIES = {
    1: ("Food & Dining", T.EXPENSE),
    2: ("Transport", T.EXPENSE),
    3: ("Shopping", T.EXPENSE),
    4: ("Gym", T.EXPENSE),
    5: ("Salary", T.INCOME),
    6: ("Other", T.INCOME),
}


def test_normalization():
    assert normalize_text("  UPI-SWIGGY/Order #123 ") == "upi swiggy order 123"
    assert normalize_for_model("UPI-SWIGGY/Order #123") == "upi swiggy order"


@pytest.mark.parametrize(
    ("text", "keyword", "expected"),
    [
        ("upi swiggy 99", "swiggy", True),
        ("upiswiggy99", "swiggy", True),  # long keywords may be glued to other text
        ("hubert store", "uber", False),  # short keywords need whole-word matches
        ("uber trip", "uber", True),
        ("monthly rent", "rent", True),
        ("parent teacher fee", "rent", False),
        ("anything", "", False),
    ],
)
def test_keyword_matching(text, keyword, expected):
    assert keyword_matches(text, keyword) is expected


def test_builtin_keywords_pick_the_users_category():
    c = Categorizer(CATEGORIES, [], [])
    s = c.suggest("UPI-SWIGGY-998123", T.EXPENSE)
    assert (s.category_id, s.method, s.matched, s.confidence) == (1, "keyword", "swiggy", 1.0)
    assert c.suggest("SALARY JAN", T.INCOME).category_id == 5
    assert c.suggest("Interest credit", T.INCOME).category_id == 6


def test_builtin_keywords_respect_transaction_type():
    c = Categorizer(CATEGORIES, [], [])
    assert c.suggest("Salary", T.EXPENSE) is None  # "salary" is an income keyword


def test_builtin_keyword_ignored_when_user_has_no_such_category():
    c = Categorizer({3: ("Shopping", T.EXPENSE)}, [], [])
    assert c.suggest("Swiggy order", T.EXPENSE) is None


def test_user_rule_beats_builtin_keyword():
    c = Categorizer(CATEGORIES, [("swiggy", 3)], [])
    s = c.suggest("UPI-SWIGGY", T.EXPENSE)
    assert (s.category_id, s.method) == (3, "rule")


def test_longest_rule_wins():
    c = Categorizer(CATEGORIES, [("amazon", 3), ("amazon fresh", 1)], [])
    assert c.suggest("Amazon Fresh order", T.EXPENSE).category_id == 1
    assert c.suggest("Amazon Pay headphones", T.EXPENSE).category_id == 3


def test_rule_for_wrong_type_is_ignored():
    c = Categorizer(CATEGORIES, [("refund", 1)], [])  # expense category, but the row is income
    assert c.suggest("Refund from shop", T.INCOME).category_id == 6  # falls back to the built-in keyword


def test_empty_description_has_no_suggestion():
    assert Categorizer(CATEGORIES, [], []).suggest("   ", T.EXPENSE) is None


def _history():
    gym = ["GOLDS GYM MONTHLY", "golds gym fee", "GOLDS GYM FEE FEB", "Golds gym quarterly", "fitness first membership",
           "FITNESS FIRST FEE", "gym trainer payment"]  # fmt: skip
    food = ["Local tiffin center", "Tiffin service weekly", "chai point", "TIFFIN CENTRE LUNCH", "Sharma dhaba",
            "dhaba stop highway", "Chai Point Indiranagar", "juice corner"]  # fmt: skip
    return [(d, T.EXPENSE, 4) for d in gym] + [(d, T.EXPENSE, 1) for d in food]


def test_model_learns_from_the_users_own_history():
    c = Categorizer(CATEGORIES, [], _history())
    gym = c.suggest("Golds gym renewal", T.EXPENSE)
    assert (gym.category_id, gym.method) == (4, "model") and gym.confidence >= 0.6
    assert c.suggest("Tiffin centre", T.EXPENSE).category_id == 1


def test_model_stays_quiet_about_things_it_has_never_seen():
    c = Categorizer(CATEGORIES, [], _history())
    assert c.suggest("zzqx wvvk plmn", T.EXPENSE) is None


def test_model_needs_enough_data_and_more_than_one_category():
    assert Categorizer(CATEGORIES, [], _history()[:5]).suggest("Golds gym renewal", T.EXPENSE) is None
    only_gym = [(d, t, c) for d, t, c in _history() if c == 4]
    assert Categorizer(CATEGORIES, [], only_gym * 3).suggest("Golds gym renewal", T.EXPENSE) is None


def test_rules_and_keywords_still_win_over_the_model():
    history = _history() + [("swiggy lunch", T.EXPENSE, 4)] * 5  # a "wrong" history
    assert Categorizer(CATEGORIES, [], history).suggest("Swiggy", T.EXPENSE).method == "keyword"
