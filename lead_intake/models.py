"""Plain data objects shared by the pipeline steps."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

# Lead.status values
STATUS_NEW = "new"
STATUS_NEEDS_REVIEW = "needs_review"
STATUS_DUPLICATE = "duplicate"

# Lead.notify_state values
NOTIFY_PENDING = "pending"
NOTIFY_SENT = "sent"
NOTIFY_FAILED = "failed"

# Lead.writeback_state values
WRITEBACK_PENDING = "pending"
WRITEBACK_DONE = "done"


@dataclass
class SourceRow:
    """One row read from the sheet (or CSV), keyed by internal field names."""

    row_number: int  # 1-based, header is row 1, so data starts at 2
    values: dict[str, str]
    link: str


@dataclass
class Lead:
    lead_id: str
    source_key: str
    source_row: int
    source_link: str
    submitted_at: datetime | None
    submitted_at_text: str
    name: str
    email: str
    phone: str
    company: str
    service: str
    budget_text: str
    budget_value: float | None
    message: str
    status: str = STATUS_NEW
    review_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicate_of: str | None = None
    priority: str = "low"
    priority_reasons: list[str] = field(default_factory=list)
    owner: str = ""
    notify_state: str = NOTIFY_PENDING
    notify_attempts: int = 0
    notified_at: str | None = None
    last_error: str | None = None
    writeback_state: str = WRITEBACK_PENDING
    raw: dict[str, str] = field(default_factory=dict)
