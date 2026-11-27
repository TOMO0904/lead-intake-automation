from __future__ import annotations

import pytest
from conftest import append_row, read_grid
from fakes import FailingNotifier, RecordingNotifier

from lead_intake.lock import LockBusy, RunLock
from lead_intake.pipeline import run_once
from lead_intake.sources import CsvSource
from lead_intake.store import Store

QUIET = lambda *_: None  # noqa: E731


def run(cfg, notifier, dry_run=False):
    source = CsvSource(cfg.csv_path, cfg.columns)
    with Store(cfg.database_path, read_only=dry_run) as store:
        return run_once(cfg, source, store, notifier, dry_run=dry_run, log=QUIET)


def lead_rows(cfg, where="1=1"):
    with Store(cfg.database_path) as store:
        return store.rows(f"SELECT * FROM leads WHERE {where} ORDER BY source_row")


def test_first_run_counts_on_sample_sheet(cfg):
    notifier = RecordingNotifier()
    r = run(cfg, notifier)
    assert (r.rows_seen, r.new_rows, r.new_leads, r.needs_review, r.duplicates) == (40, 40, 30, 6, 4)
    assert r.status == "ok" and r.emails_sent == 3 and r.leads_notified == 40
    assert sorted(m["To"] for m in notifier.sent) == [
        "exteriors@example.com",
        "kitchens@example.com",
        "office@example.com",
    ]
    with Store(cfg.database_path) as store:
        assert store.count_leads() == 40
        run_row = store.rows("SELECT * FROM runs")[0]
    assert (run_row["status"], run_row["new_leads"], run_row["needs_review"], run_row["duplicates"]) == (
        "ok", 30, 6, 4)


def test_cleaned_values_are_stored(cfg):
    run(cfg, RecordingNotifier())
    rows = {r["source_row"]: r for r in lead_rows(cfg)}
    marcus = rows[4]  # "  marcus   reyes ", MARCUS.REYES@EXAMPLE.COM
    assert (marcus["name"], marcus["email"], marcus["phone"]) == (
        "Marcus Reyes", "marcus.reyes@example.com", "+1 (312) 555-0102")
    sebastian = rows[41]  # service typed as "kitchen REMODEL"
    assert sebastian["service"] == "Kitchen remodel" and sebastian["owner"] == "kitchens@example.com"
    assert sebastian["priority"] == "high" and sebastian["budget_value"] == 50000


def test_duplicates_and_window(cfg):
    run(cfg, RecordingNotifier())
    dups = lead_rows(cfg, "status = 'duplicate'")
    assert [r["name"] for r in dups] == ["Marcus Reyes", "Olivia Bennett", "Aisha Rahman", "Hannah O'Connor"]
    aisha = [r for r in dups if r["name"] == "Aisha Rahman"][0]
    assert aisha["owner"] == "exteriors@example.com"  # follows the original lead's owner
    victoria = lead_rows(cfg, "email = 'victoria.hale@example.com'")
    assert [r["status"] for r in victoria] == ["new", "new"]  # 45 days apart > 30-day window


def test_invalid_rows_are_kept_for_review_not_dropped(cfg):
    notifier = RecordingNotifier()
    run(cfg, notifier)
    review = lead_rows(cfg, "status = 'needs_review'")
    assert len(review) == 6 and {r["owner"] for r in review} == {"office@example.com"}
    office = [m for m in notifier.sent if m["To"] == "office@example.com"][0]
    assert "6 need review" in office["Subject"]
    text = office.get_body(preferencelist=("plain",)).get_content()
    assert "invalid email 'daniel.kim@example'" in text and "missing name" in text


def test_second_run_sends_and_inserts_nothing(cfg):
    run(cfg, RecordingNotifier())
    sheet_after_first = read_grid(cfg.csv_path)
    notifier = RecordingNotifier()
    r = run(cfg, notifier)
    assert notifier.sent == []
    assert (r.new_rows, r.already_processed, r.emails_sent, r.rows_written_back) == (0, 40, 0, 0)
    with Store(cfg.database_path) as store:
        assert store.count_leads() == 40
        assert len(store.rows("SELECT * FROM runs")) == 2
    assert read_grid(cfg.csv_path) == sheet_after_first


def test_only_new_rows_are_processed_later(cfg):
    run(cfg, RecordingNotifier())
    append_row(cfg.csv_path, {
        "Timestamp": "2026-11-26 09:00:00", "Full Name": "Quinn Parker", "Email": "quinn.parker@example.com",
        "Phone": "312-555-0177", "Service": "Roof repair", "Budget": "$13,000", "Message": "New roof quote."})
    notifier = RecordingNotifier()
    r = run(cfg, notifier)
    assert (r.new_rows, r.new_leads, r.emails_sent) == (1, 1, 1)
    assert notifier.sent[0]["To"] == "exteriors@example.com"
    assert notifier.sent[0]["Subject"] == "[Leads] 1 new lead (1 high priority)"


def test_header_columns_written_back(cfg):
    run(cfg, RecordingNotifier())
    grid = read_grid(cfg.csv_path)
    assert grid[0][-3:] == ["Status", "Lead ID", "Processed At"]
    olivia = [row for row in grid[1:] if row[1] == "Olivia Bennett"]
    assert olivia[1][8] == f"Duplicate of {olivia[0][9]}"
    assert grid[2][8] == "Notified (high)"
    assert grid[5][8] == "Needs review: invalid email 'daniel.kim@example'"


def test_edited_row_with_lead_id_is_not_notified_again(cfg):
    run(cfg, RecordingNotifier())
    grid = read_grid(cfg.csv_path)
    grid[2][7] = grid[2][7] + " (edited later by staff)"  # changes the fingerprint...
    import csv

    with cfg.csv_path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(grid)
    notifier = RecordingNotifier()
    r = run(cfg, notifier)  # ...but the written-back Lead ID still identifies it
    assert r.new_rows == 0 and notifier.sent == []


def test_failed_email_is_retried_next_run_without_duplicates(cfg):
    failing = FailingNotifier(fail_for={"kitchens@example.com"})
    r1 = run(cfg, failing)
    assert r1.status == "partial" and r1.emails_sent == 2 and r1.notify_failed == 14
    failed = lead_rows(cfg, "notify_state = 'failed'")
    assert len(failed) == 14 and all(r["notify_attempts"] == 1 for r in failed)
    grid = read_grid(cfg.csv_path)
    assert sum(1 for row in grid[1:] if row[8] == "Notification failed - will retry") == 14

    notifier = RecordingNotifier()
    r2 = run(cfg, notifier)
    assert r2.new_rows == 0 and r2.retried == 14 and r2.status == "ok"
    assert [m["To"] for m in notifier.sent] == ["kitchens@example.com"]  # only the failed digest
    assert lead_rows(cfg, "notify_state <> 'sent'") == []
    grid = read_grid(cfg.csv_path)
    assert not any(row[8] == "Notification failed - will retry" for row in grid[1:])

    notifier3 = RecordingNotifier()
    run(cfg, notifier3)
    assert notifier3.sent == []


def test_sheet_write_back_failure_is_retried(cfg, monkeypatch):
    calls = {"n": 0}
    original = CsvSource.write_status

    def flaky(self, updates):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("file is open in Excel")
        return original(self, updates)

    monkeypatch.setattr(CsvSource, "write_status", flaky)
    r1 = run(cfg, RecordingNotifier())
    assert r1.status == "partial" and r1.emails_sent == 3 and r1.rows_written_back == 0
    notifier = RecordingNotifier()
    r2 = run(cfg, notifier)
    assert notifier.sent == [] and r2.rows_written_back == 40 and r2.status == "ok"
    assert lead_rows(cfg, "writeback_state <> 'done'") == []


def test_dry_run_sends_and_saves_nothing(cfg):
    before = read_grid(cfg.csv_path)
    r = run(cfg, None, dry_run=True)
    assert r.dry_run and len(r.messages) == 3 and r.leads_notified == 40 and r.emails_sent == 0
    assert not cfg.database_path.exists()
    assert read_grid(cfg.csv_path) == before


def test_dry_run_after_real_run_shows_nothing_new(cfg):
    run(cfg, RecordingNotifier())
    r = run(cfg, None, dry_run=True)
    assert r.new_rows == 0 and r.messages == []


def test_lock_prevents_overlapping_runs(tmp_path):
    lock_path = tmp_path / "leads.lock"
    with RunLock(lock_path):
        with pytest.raises(LockBusy):
            RunLock(lock_path).acquire()
    with RunLock(lock_path):  # released, can be taken again
        pass


def test_stale_lock_is_taken_over(tmp_path):
    import os
    import time

    lock_path = tmp_path / "leads.lock"
    lock_path.write_text("pid=1\n")
    old = time.time() - 3600
    os.utime(lock_path, (old, old))
    with RunLock(lock_path, stale_after_minutes=30):
        assert lock_path.exists()
    assert not lock_path.exists()
