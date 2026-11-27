"""SQLite storage: the record of every lead and every run.

The ``leads`` table is also what makes runs idempotent: a row whose source key
(or written-back Lead ID) is already stored is never inserted or notified again.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .models import NOTIFY_FAILED, NOTIFY_PENDING, NOTIFY_SENT, WRITEBACK_DONE, Lead
from .rules import PriorContact

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    source        TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'running',  -- running | ok | partial | error
    rows_seen     INTEGER DEFAULT 0,
    new_rows      INTEGER DEFAULT 0,
    new_leads     INTEGER DEFAULT 0,
    needs_review  INTEGER DEFAULT 0,
    duplicates    INTEGER DEFAULT 0,
    emails_sent   INTEGER DEFAULT 0,
    leads_notified INTEGER DEFAULT 0,
    notify_failed INTEGER DEFAULT 0,
    rows_written_back INTEGER DEFAULT 0,
    error         TEXT
);

CREATE TABLE IF NOT EXISTS leads (
    id               TEXT PRIMARY KEY,
    source_key       TEXT NOT NULL UNIQUE,
    source_row       INTEGER,
    source_link      TEXT,
    submitted_at     TEXT,
    submitted_at_text TEXT,
    name             TEXT,
    email            TEXT,
    phone            TEXT,
    company          TEXT,
    service          TEXT,
    budget_text      TEXT,
    budget_value     REAL,
    message          TEXT,
    status           TEXT NOT NULL,              -- new | needs_review | duplicate
    review_reasons   TEXT NOT NULL DEFAULT '[]', -- JSON list
    warnings         TEXT NOT NULL DEFAULT '[]', -- JSON list
    duplicate_of     TEXT,
    priority         TEXT NOT NULL,
    priority_reasons TEXT NOT NULL DEFAULT '[]', -- JSON list
    owner            TEXT NOT NULL,
    notify_state     TEXT NOT NULL,              -- pending | sent | failed
    notify_attempts  INTEGER NOT NULL DEFAULT 0,
    notified_at      TEXT,
    last_error       TEXT,
    writeback_state  TEXT NOT NULL,              -- pending | done
    raw_json         TEXT,
    first_run_id     INTEGER REFERENCES runs(id),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email);
CREATE INDEX IF NOT EXISTS idx_leads_notify ON leads(notify_state);
"""

_TS = "%Y-%m-%d %H:%M:%S"


def _ts(value: datetime | None) -> str | None:
    return value.strftime(_TS) if value else None


def _now() -> str:
    return datetime.now().strftime(_TS)


class Store:
    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        self.path = Path(path)
        self.read_only = read_only
        if read_only:
            if self.path.exists():
                uri = self.path.resolve().as_uri() + "?mode=ro"
                self.conn = sqlite3.connect(uri, uri=True)
            else:  # dry run before the first real run: nothing stored yet
                self.conn = sqlite3.connect(":memory:")
                self.conn.executescript(SCHEMA)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(self.path)
            self.conn.executescript(SCHEMA)
        self.conn.row_factory = sqlite3.Row

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _write(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        if self.read_only:
            raise RuntimeError("store is read-only (dry run)")
        return self.conn.execute(sql, tuple(params))

    def commit(self) -> None:
        if not self.read_only:
            self.conn.commit()

    # ----- runs ---------------------------------------------------------
    def start_run(self, source: str) -> int:
        cur = self._write("INSERT INTO runs (started_at, source) VALUES (?, ?)", (_now(), source))
        self.commit()
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, status: str, counts: dict[str, int], error: str | None = None) -> None:
        cols = ", ".join(f"{k} = ?" for k in counts)
        self._write(
            f"UPDATE runs SET finished_at = ?, status = ?, error = ?, {cols} WHERE id = ?",
            (_now(), status, error, *counts.values(), run_id),
        )
        self.commit()

    # ----- leads --------------------------------------------------------
    def known_lead_id(self, source_key: str, lead_id_cell: str) -> str | None:
        row = self.conn.execute(
            "SELECT id FROM leads WHERE source_key = ? OR (? <> '' AND id = ?)",
            (source_key, lead_id_cell, lead_id_cell),
        ).fetchone()
        return row["id"] if row else None

    def prior_contacts(self) -> list[PriorContact]:
        rows = self.conn.execute(
            "SELECT id, email, submitted_at, duplicate_of, owner FROM leads "
            "WHERE status IN ('new', 'duplicate') AND submitted_at IS NOT NULL"
        ).fetchall()
        return [
            PriorContact(
                lead_id=r["id"],
                email=r["email"],
                submitted_at=datetime.strptime(r["submitted_at"], _TS),
                original_id=r["duplicate_of"] or r["id"],
                owner=r["owner"],
            )
            for r in rows
        ]

    def insert_lead(self, lead: Lead, run_id: int | None) -> None:
        now = _now()
        self._write(
            """INSERT INTO leads (id, source_key, source_row, source_link, submitted_at, submitted_at_text,
                name, email, phone, company, service, budget_text, budget_value, message, status,
                review_reasons, warnings, duplicate_of, priority, priority_reasons, owner,
                notify_state, notify_attempts, writeback_state, raw_json, first_run_id, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                lead.lead_id, lead.source_key, lead.source_row, lead.source_link,
                _ts(lead.submitted_at), lead.submitted_at_text, lead.name, lead.email, lead.phone,
                lead.company, lead.service, lead.budget_text, lead.budget_value, lead.message,
                lead.status, json.dumps(lead.review_reasons), json.dumps(lead.warnings),
                lead.duplicate_of, lead.priority, json.dumps(lead.priority_reasons), lead.owner,
                lead.notify_state, lead.notify_attempts, lead.writeback_state,
                json.dumps(lead.raw, ensure_ascii=False), run_id, now, now,
            ),
        )

    def update_source_row(self, lead_id: str, row_number: int, link: str) -> None:
        self._write(
            "UPDATE leads SET source_row = ?, source_link = ? WHERE id = ? AND source_row IS NOT ?",
            (row_number, link, lead_id, row_number),
        )

    def leads_to_notify(self) -> list[Lead]:
        rows = self.conn.execute(
            "SELECT * FROM leads WHERE notify_state IN (?, ?) ORDER BY submitted_at, id",
            (NOTIFY_PENDING, NOTIFY_FAILED),
        ).fetchall()
        return [self._to_lead(r) for r in rows]

    def leads_to_write_back(self) -> list[Lead]:
        rows = self.conn.execute(
            "SELECT * FROM leads WHERE writeback_state <> ? ORDER BY source_row", (WRITEBACK_DONE,)
        ).fetchall()
        return [self._to_lead(r) for r in rows]

    def mark_notified(self, lead_ids: list[str]) -> None:
        now = _now()
        for lead_id in lead_ids:
            self._write(
                "UPDATE leads SET notify_state = ?, notified_at = ?, notify_attempts = notify_attempts + 1,"
                " last_error = NULL, updated_at = ? WHERE id = ?",
                (NOTIFY_SENT, now, now, lead_id),
            )

    def mark_notify_failed(self, lead_ids: list[str], error: str) -> None:
        now = _now()
        for lead_id in lead_ids:
            self._write(
                "UPDATE leads SET notify_state = ?, notify_attempts = notify_attempts + 1,"
                " last_error = ?, updated_at = ? WHERE id = ?",
                (NOTIFY_FAILED, error[:500], now, lead_id),
            )

    def mark_written_back(self, lead_ids: list[str]) -> None:
        now = _now()
        for lead_id in lead_ids:
            self._write(
                "UPDATE leads SET writeback_state = ?, updated_at = ? WHERE id = ?", (WRITEBACK_DONE, now, lead_id)
            )

    def count_leads(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0])

    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    @staticmethod
    def _to_lead(r: sqlite3.Row) -> Lead:
        return Lead(
            lead_id=r["id"],
            source_key=r["source_key"],
            source_row=r["source_row"],
            source_link=r["source_link"] or "",
            submitted_at=datetime.strptime(r["submitted_at"], _TS) if r["submitted_at"] else None,
            submitted_at_text=r["submitted_at_text"] or "",
            name=r["name"] or "",
            email=r["email"] or "",
            phone=r["phone"] or "",
            company=r["company"] or "",
            service=r["service"] or "",
            budget_text=r["budget_text"] or "",
            budget_value=r["budget_value"],
            message=r["message"] or "",
            status=r["status"],
            review_reasons=json.loads(r["review_reasons"]),
            warnings=json.loads(r["warnings"]),
            duplicate_of=r["duplicate_of"],
            priority=r["priority"],
            priority_reasons=json.loads(r["priority_reasons"]),
            owner=r["owner"],
            notify_state=r["notify_state"],
            notify_attempts=r["notify_attempts"],
            notified_at=r["notified_at"],
            last_error=r["last_error"],
            writeback_state=r["writeback_state"],
            raw=json.loads(r["raw_json"] or "{}"),
        )
