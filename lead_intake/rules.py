"""Business rules: priority scoring, duplicate detection and owner routing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import PRIORITY_ORDER, PriorityRule


def _has_keyword(text: str, keyword: str) -> bool:
    return re.search(r"\b" + re.escape(keyword) + r"\b", text, re.IGNORECASE) is not None


def score_priority(
    budget_value: float | None,
    service: str,
    message: str,
    rules: list[PriorityRule],
    default: str = "low",
) -> tuple[str, list[str]]:
    """Return (priority, reasons). Every matching rule is listed; the highest wins.

    A rule matches when all of its conditions hold (budget_gte, keywords_any,
    services_any). Keywords are matched as whole words in the message and the
    service name, case-insensitively.
    """
    best = default
    reasons: list[str] = []
    text = f"{service}\n{message}"
    for rule in rules:
        detail: list[str] = []
        if rule.budget_gte is not None:
            if budget_value is None or budget_value < rule.budget_gte:
                continue
            detail.append(f"budget {budget_value:,.0f} >= {rule.budget_gte:,.0f}")
        if rule.keywords_any:
            hits = [k for k in rule.keywords_any if _has_keyword(text, k)]
            if not hits:
                continue
            detail.append("keyword " + ", ".join(f"'{h}'" for h in hits))
        if rule.services_any:
            if service.lower() not in rule.services_any:
                continue
            detail.append(f"service '{service}'")
        reasons.append(f"{rule.priority}: {rule.name} ({'; '.join(detail) or 'always'})")
        if PRIORITY_ORDER[rule.priority] > PRIORITY_ORDER[best]:
            best = rule.priority
    return best, reasons


@dataclass
class PriorContact:
    lead_id: str
    email: str
    submitted_at: datetime
    original_id: str  # the first lead in the chain of repeat inquiries
    owner: str


def find_duplicate(
    email: str,
    submitted_at: datetime,
    history: list[PriorContact],
    window_days: int,
) -> PriorContact | None:
    """Most recent earlier inquiry from the same email within the window."""
    window = timedelta(days=window_days)
    best: PriorContact | None = None
    for prior in history:
        if prior.email != email:
            continue
        delta = submitted_at - prior.submitted_at
        if timedelta(0) <= delta <= window and (best is None or prior.submitted_at > best.submitted_at):
            best = prior
    return best


def route_owner(service: str, owners_by_service: dict[str, str], default_owner: str) -> str:
    return owners_by_service.get(service.lower(), default_owner)
