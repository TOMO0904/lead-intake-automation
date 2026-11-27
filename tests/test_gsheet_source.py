"""Google Sheets path, tested with a fake gspread client (no network, no account)."""

from __future__ import annotations

from conftest import read_grid
from fakes import FakeClient, FakeSpreadsheet, FakeWorksheet, RecordingNotifier

from lead_intake.pipeline import run_once
from lead_intake.sources import GoogleSheetSource
from lead_intake.sources.base import StatusUpdate, column_letter
from lead_intake.store import Store

SHEET_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


def make_source(cfg, grid):
    ws = FakeWorksheet("Form Responses 1", grid, gid=987)
    client = FakeClient({SHEET_ID: FakeSpreadsheet(SHEET_ID, {"Form Responses 1": ws})})
    return GoogleSheetSource(client, SHEET_ID, "Form Responses 1", cfg.columns), ws


def test_column_letter():
    assert [column_letter(i) for i in (0, 7, 25, 26, 27, 51, 52)] == ["A", "H", "Z", "AA", "AB", "AZ", "BA"]


def test_reads_rows_with_links_and_skips_blank_rows(cfg):
    grid = [
        ["timestamp ", "FULL NAME", "Email", "Phone", "Service", "Budget", "Message"],  # header case/space differ
        ["11/20/2026 9:15:00", "Ana Silva", "ana.silva@example.com", "312-555-0150", "Painting", "$500", "Hi"],
        ["", "", "", "", "", "", ""],
        ["11/21/2026 10:00:00", "Ben Ito", "ben.ito@example.com", "", "Roof repair", "", "Leak"],
    ]
    source, _ = make_source(cfg, grid)
    rows = source.read_rows()
    assert [r.row_number for r in rows] == [2, 4]
    assert rows[0].values["name"] == "Ana Silva" and rows[0].values["company"] == ""  # missing column -> ""
    assert rows[1].link == f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit#gid=987&range=A4"


def test_write_back_adds_headers_and_columns_in_one_batch(cfg):
    grid = [["Timestamp", "Full Name", "Email"], ["2026-11-20 09:15:00", "Ana Silva", "ana.silva@example.com"]]
    source, ws = make_source(cfg, grid)
    assert ws.col_count == 3
    source.write_status([StatusUpdate(2, "Notified (low)", "L-ABC", "2026-11-27 10:00")])
    assert ws.col_count == 6 and len(ws.batch_calls) == 1
    assert ws.grid[0] == ["Timestamp", "Full Name", "Email", "Status", "Lead ID", "Processed At"]
    assert ws.grid[1][3:] == ["Notified (low)", "L-ABC", "2026-11-27 10:00"]


def test_full_pipeline_over_fake_sheet_is_idempotent(cfg):
    grid = read_grid(cfg.csv_path)  # the same 40 sample rows, as a Google Sheet
    source, ws = make_source(cfg, grid)
    notifier = RecordingNotifier()
    with Store(cfg.database_path) as store:
        r1 = run_once(cfg, source, store, notifier, log=lambda *_: None)
    assert (r1.new_leads, r1.needs_review, r1.duplicates, r1.emails_sent, r1.rows_written_back) == (30, 6, 4, 3, 40)
    assert ws.grid[0][-3:] == ["Status", "Lead ID", "Processed At"]
    assert ws.grid[2][8] == "Notified (high)" and ws.grid[2][9].startswith("L-")
    html = notifier.sent[0].get_body(preferencelist=("html",)).get_content()
    assert f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit#gid=987&amp;range=A" in html

    notifier2 = RecordingNotifier()
    with Store(cfg.database_path) as store:
        r2 = run_once(cfg, source, store, notifier2, log=lambda *_: None)
    assert r2.new_rows == 0 and notifier2.sent == [] and len(ws.batch_calls) == 1


def test_sheet_api_error_on_write_back_is_retried(cfg):
    source, ws = make_source(cfg, read_grid(cfg.csv_path))
    ws.fail_next_write = True
    with Store(cfg.database_path) as store:
        r1 = run_once(cfg, source, store, RecordingNotifier(), log=lambda *_: None)
        assert r1.status == "partial" and r1.emails_sent == 3
        notifier = RecordingNotifier()
        r2 = run_once(cfg, source, store, notifier, log=lambda *_: None)
    assert notifier.sent == [] and r2.rows_written_back == 40 and r2.status == "ok"
