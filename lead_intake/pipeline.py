"""One run: read rows -> clean -> dedupe -> prioritise -> notify -> record -> write back.

Idempotency in short:
* a row is "known" when its fingerprint or its written-back Lead ID is in SQLite;
  known rows are never inserted or notified again;
* new leads are stored with notify_state=pending *before* any email is sent;
* every run sends whatever is still pending or failed, one digest per owner, and
  marks those leads sent only after the SMTP server accepted the message;
* the sheet's Status column is written last; if that fails it is retried next run.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from typing import Callable, Protocol

from .config import Config
from .models import (
    NOTIFY_FAILED,
    NOTIFY_SENT,
    STATUS_DUPLICATE,
    STATUS_NEEDS_REVIEW,
    STATUS_NEW,
    Lead,
    SourceRow,
)
from .normalize import clean_text, lead_id_for, normalize_values, source_key
from .notify import build_digests, build_message
from .rules import PriorContact, find_duplicate, route_owner, score_priority
from .sources.base import WRITEBACK_FIELDS, Source, StatusUpdate
from .store import Store


class Notifier(Protocol):
    def send(self, msg: EmailMessage) -> None: ...


@dataclass
class RunResult:
    run_id: int | None
    dry_run: bool
    rows_seen: int = 0
    already_processed: int = 0
    new_rows: int = 0
    new_leads: int = 0
    needs_review: int = 0
    duplicates: int = 0
    retried: int = 0
    emails_sent: int = 0
    leads_notified: int = 0
    notify_failed: int = 0
    rows_written_back: int = 0
    status: str = "ok"
    errors: list[str] = field(default_factory=list)
    messages: list[EmailMessage] = field(default_factory=list)
    new: list[Lead] = field(default_factory=list)

    def summary(self) -> str:
        head = "DRY RUN (nothing sent or saved)" if self.dry_run else f"Run #{self.run_id}"
        verb = "would send" if self.dry_run else "sent"
        return (
            f"{head}: {self.rows_seen} rows read, {self.already_processed} already processed, "
            f"{self.new_rows} new -> {self.new_leads} leads, {self.needs_review} need review, "
            f"{self.duplicates} duplicates | {verb} {len(self.messages) if self.dry_run else self.emails_sent} "
            f"email(s) covering {self.leads_notified} lead(s), {self.notify_failed} failed"
            + (f", {self.retried} retried from earlier runs" if self.retried else "")
            + (f" | sheet rows updated: {self.rows_written_back}" if not self.dry_run else "")
            + f" | status: {self.status}"
        )


def _status_text(lead: Lead) -> str:
    if lead.notify_state == NOTIFY_FAILED:
        return "Notification failed - will retry"
    if lead.status == STATUS_NEEDS_REVIEW:
        return "Needs review: " + "; ".join(lead.review_reasons)
    if lead.status == STATUS_DUPLICATE:
        return f"Duplicate of {lead.duplicate_of}"
    return f"Notified ({lead.priority})"


def _build_lead(row: SourceRow, key: str, cfg: Config) -> Lead:
    n = normalize_values(row.values, cfg.timestamp_formats, cfg.default_country_code)
    service = cfg.canonical_services.get(n.service.lower(), n.service)
    priority, reasons = score_priority(n.budget_value, service, n.message, cfg.priority_rules, cfg.priority_default)
    lead = Lead(
        lead_id=lead_id_for(key),
        source_key=key,
        source_row=row.row_number,
        source_link=row.link,
        submitted_at=n.submitted_at,
        submitted_at_text=(
            n.submitted_at.strftime("%Y-%m-%d %H:%M") if n.submitted_at else clean_text(row.values.get("submitted_at"))
        ),
        name=n.name,
        email=n.email,
        phone=n.phone,
        company=n.company,
        service=service,
        budget_text=n.budget_text,
        budget_value=n.budget_value,
        message=n.message,
        review_reasons=n.review_reasons,
        warnings=n.warnings,
        priority=priority,
        priority_reasons=reasons,
        raw={k: v for k, v in row.values.items() if k not in WRITEBACK_FIELDS},
    )
    if lead.review_reasons:
        lead.status = STATUS_NEEDS_REVIEW
        lead.owner = cfg.default_owner
    return lead


def run_once(
    cfg: Config,
    source: Source,
    store: Store,
    notifier: Notifier | None,
    *,
    dry_run: bool = False,
    log: Callable[[str], None] = print,
) -> RunResult:
    run_id = None if dry_run else store.start_run(source.describe())
    result = RunResult(run_id=run_id, dry_run=dry_run)
    try:
        _run(cfg, source, store, notifier, result, log)
    except Exception as exc:
        result.status = "error"
        result.errors.append(f"{type(exc).__name__}: {exc}")
        if run_id is not None:
            store.conn.rollback()
            store.finish_run(run_id, "error", _counts(result), result.errors[-1])
        raise
    if run_id is not None:
        store.finish_run(run_id, result.status, _counts(result), "; ".join(result.errors) or None)
    return result


def _counts(r: RunResult) -> dict[str, int]:
    return {
        "rows_seen": r.rows_seen,
        "new_rows": r.new_rows,
        "new_leads": r.new_leads,
        "needs_review": r.needs_review,
        "duplicates": r.duplicates,
        "emails_sent": r.emails_sent,
        "leads_notified": r.leads_notified,
        "notify_failed": r.notify_failed,
        "rows_written_back": r.rows_written_back,
    }


def _run(cfg: Config, source: Source, store: Store, notifier: Notifier | None, result: RunResult, log) -> None:
    dry_run = result.dry_run

    # 1. Detect new rows ------------------------------------------------------
    rows = source.read_rows()
    result.rows_seen = len(rows)
    row_of: dict[str, SourceRow] = {}
    new_items: list[tuple[str, SourceRow]] = []
    seen: dict[str, int] = {}
    for row in rows:
        key = source_key(row.values)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:  # the very same submission pasted twice: keep both rows apart
            key = hashlib.sha256(f"{key}:{seen[key]}".encode()).hexdigest()
        known = store.known_lead_id(key, clean_text(row.values.get("lead_id")))
        if known:
            result.already_processed += 1
            row_of[known] = row
            if not dry_run:
                store.update_source_row(known, row.row_number, row.link)
            continue
        new_items.append((key, row))
    result.new_rows = len(new_items)

    # 2. Clean, validate, dedupe, prioritise, route ------------------------
    leads = [_build_lead(row, key, cfg) for key, row in new_items]
    for lead, (_, row) in zip(leads, new_items):
        row_of[lead.lead_id] = row
    history = store.prior_contacts()
    valid = sorted(
        (l for l in leads if l.status != STATUS_NEEDS_REVIEW),
        key=lambda l: (l.submitted_at, l.source_row),
    )
    for lead in valid:
        prior = find_duplicate(lead.email, lead.submitted_at, history, cfg.dedupe_window_days)
        if prior:
            lead.status = STATUS_DUPLICATE
            lead.duplicate_of = prior.original_id
            lead.owner = prior.owner
        else:
            lead.status = STATUS_NEW
            lead.owner = route_owner(lead.service, cfg.owners_by_service, cfg.default_owner)
        history.append(
            PriorContact(lead.lead_id, lead.email, lead.submitted_at, lead.duplicate_of or lead.lead_id, lead.owner)
        )
    result.new = leads
    result.new_leads = sum(1 for l in leads if l.status == STATUS_NEW)
    result.duplicates = sum(1 for l in leads if l.status == STATUS_DUPLICATE)
    result.needs_review = sum(1 for l in leads if l.status == STATUS_NEEDS_REVIEW)

    # 3. Record before notifying (so a crash cannot lose a lead) ----------
    if not dry_run:
        for lead in leads:
            store.insert_lead(lead, result.run_id)
        store.commit()

    # 4. Notify: everything pending or failed, one digest per owner -------
    if dry_run:
        pending = store.leads_to_notify() + leads
    else:
        pending = store.leads_to_notify()
    new_ids = {l.lead_id for l in leads}
    result.retried = sum(1 for l in pending if l.lead_id not in new_ids)
    for digest in build_digests(pending):
        msg = build_message(digest, cfg, result.run_id)
        ids = [l.lead_id for l in digest.leads]
        result.messages.append(msg)
        if dry_run:
            result.leads_notified += len(ids)
            log(f"  would email {digest.owner}: {msg['Subject']}")
            continue
        try:
            assert notifier is not None
            notifier.send(msg)
        except Exception as exc:  # SMTP down, auth error, ...: retry next run
            store.mark_notify_failed(ids, f"{type(exc).__name__}: {exc}")
            result.notify_failed += len(ids)
            result.errors.append(f"email to {digest.owner} failed: {type(exc).__name__}: {exc}")
            for lead in digest.leads:
                lead.notify_state = NOTIFY_FAILED
        else:
            store.mark_notified(ids)
            result.emails_sent += 1
            result.leads_notified += len(ids)
            for lead in digest.leads:
                lead.notify_state = NOTIFY_SENT
        store.commit()

    if dry_run:
        return

    # 5. Write the status back to the sheet --------------------------------
    processed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    targets = [l for l in store.leads_to_write_back() if l.lead_id in row_of]
    updates = [
        StatusUpdate(row_of[l.lead_id].row_number, _status_text(l), l.lead_id, processed_at)
        for l in targets
        if l.notify_state in (NOTIFY_SENT, NOTIFY_FAILED)
    ]
    try:
        result.rows_written_back = source.write_status(updates)
    except Exception as exc:
        result.errors.append(f"sheet write-back failed (will retry): {type(exc).__name__}: {exc}")
    else:
        store.mark_written_back([l.lead_id for l in targets if l.notify_state == NOTIFY_SENT])
        store.commit()

    if result.errors:
        result.status = "partial"
