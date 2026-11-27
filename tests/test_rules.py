from datetime import datetime

from lead_intake.config import PriorityRule
from lead_intake.rules import PriorContact, find_duplicate, route_owner, score_priority

RULES = [
    PriorityRule("large job", "high", budget_gte=10000),
    PriorityRule("urgent wording", "high", keywords_any=["urgent", "asap", "leak", "as soon as possible"]),
    PriorityRule("mid-size job", "medium", budget_gte=3000),
    PriorityRule("commercial client", "medium", keywords_any=["office", "restaurant"]),
    PriorityRule("roof season", "medium", services_any=["roof repair"]),
]


def test_budget_thresholds():
    assert score_priority(18000, "Kitchen remodel", "", RULES)[0] == "high"
    assert score_priority(10000, "Kitchen remodel", "", RULES)[0] == "high"  # boundary is inclusive
    assert score_priority(9999, "Kitchen remodel", "", RULES)[0] == "medium"
    assert score_priority(2999, "Kitchen remodel", "", RULES)[0] == "low"
    assert score_priority(None, "Kitchen remodel", "", RULES)[0] == "low"


def test_keywords_are_whole_words_and_case_insensitive():
    assert score_priority(None, "Painting", "Need this ASAP!", RULES)[0] == "high"
    assert score_priority(None, "Painting", "please, as soon as possible", RULES)[0] == "high"
    # "leakage"/"wasap" must not trigger "leak"/"asap"
    assert score_priority(None, "Painting", "no leakage, wasap", RULES)[0] == "low"


def test_all_matching_rules_are_explained_highest_wins():
    priority, reasons = score_priority(4000, "Roof repair", "Small office, there is a leak", RULES)
    assert priority == "high"
    assert reasons == [
        "high: urgent wording (keyword 'leak')",
        "medium: mid-size job (budget 4,000 >= 3,000)",
        "medium: commercial client (keyword 'office')",
        "medium: roof season (service 'Roof repair')",
    ]


def test_default_priority_is_configurable():
    assert score_priority(None, "", "", [], default="medium") == ("medium", [])


def _prior(lead_id, email, when, original=None):
    return PriorContact(lead_id, email, when, original or lead_id, "owner@example.com")


def test_duplicate_within_window():
    history = [_prior("L-1", "a@example.com", datetime(2026, 11, 2, 9))]
    dup = find_duplicate("a@example.com", datetime(2026, 11, 20, 9), history, 30)
    assert dup is not None and dup.lead_id == "L-1"


def test_duplicate_window_boundary_and_outside():
    history = [_prior("L-1", "a@example.com", datetime(2026, 10, 1, 9))]
    assert find_duplicate("a@example.com", datetime(2026, 10, 31, 9), history, 30) is not None  # exactly 30 days
    assert find_duplicate("a@example.com", datetime(2026, 10, 31, 9, 1), history, 30) is None
    assert find_duplicate("b@example.com", datetime(2026, 10, 2, 9), history, 30) is None


def test_duplicate_picks_most_recent_and_keeps_original_id():
    history = [
        _prior("L-1", "a@example.com", datetime(2026, 11, 1)),
        _prior("L-2", "a@example.com", datetime(2026, 11, 10), original="L-1"),
    ]
    dup = find_duplicate("a@example.com", datetime(2026, 11, 12), history, 30)
    assert dup.lead_id == "L-2" and dup.original_id == "L-1"


def test_route_owner_case_insensitive_with_default():
    owners = {"kitchen remodel": "kitchens@example.com"}
    assert route_owner("Kitchen Remodel", owners, "office@example.com") == "kitchens@example.com"
    assert route_owner("Handyman", owners, "office@example.com") == "office@example.com"
