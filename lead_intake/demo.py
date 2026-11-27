"""`python -m lead_intake demo`: the whole flow on this machine, nothing leaves it.

* copies data/sample_leads.csv to .demo/leads_sheet.csv (the stand-in "sheet")
  the first time, or again with --reset;
* starts a local SMTP server on a free 127.0.0.1 port;
* runs the normal pipeline against it;
* prints the emails that arrived and what is now in SQLite, and saves the
  emails (.eml + .html), the updated sheet and database exports to --out.

State is kept between runs on purpose, so running it twice shows that the
second run finds nothing new and sends nothing.
"""

from __future__ import annotations

import csv
import shutil
from datetime import datetime
from pathlib import Path

from .config import SmtpConfig, load_config
from .lock import RunLock
from .notify import SmtpNotifier
from .pipeline import run_once
from .smtp_sink import SmtpSink
from .sources import CsvSource
from .store import Store

SIMULATED_LEADS = [
    {
        "Full Name": "priya NAIR",
        "Email": " Priya.Nair@Example.com ",
        "Phone": "312.555.0188",
        "Company": "Nair Family Dental (fictional)",
        "Service": "Bathroom remodel",
        "Budget": "$14k",
        "Message": "Second-floor bathroom is leaking into the ceiling below. Need someone ASAP.",
    },
    {
        "Full Name": "Tom Weller",
        "Email": "tom.weller@example.com",
        "Phone": "(646) 555-0123",
        "Company": "",
        "Service": "Painting",
        "Budget": "about 2,000",
        "Message": "Two bedrooms, walls only. Flexible on dates.",
    },
]


def _export(store: Store, sql: str, path: Path) -> int:
    rows = store.rows(sql)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        if rows:
            writer.writerow(rows[0].keys())
        writer.writerows(tuple(r) for r in rows)
    return len(rows)


def _append_simulated_lead(sheet: Path) -> str:
    with sheet.open(newline="", encoding="utf-8-sig") as fh:
        grid = list(csv.reader(fh))
    header = grid[0]
    email_col = header.index("Email")
    simulated = {lead["Email"].strip().lower() for lead in SIMULATED_LEADS}
    existing = sum(1 for r in grid[1:] if len(r) > email_col and r[email_col].strip().lower() in simulated)
    template = dict(SIMULATED_LEADS[existing % len(SIMULATED_LEADS)])
    template["Timestamp"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    grid.append([template.get(h, "") for h in header])
    with sheet.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(grid)
    return f"{template['Full Name'].strip()} <{template['Email'].strip()}>"


def _clear_generated(out_dir: Path) -> None:
    """Remove only files this command creates (never anything else in --out)."""
    for pattern in ("email-*.eml", "email-*.html", "sheet_after_run.csv", "db_leads.csv", "db_runs.csv"):
        for f in out_dir.glob(pattern):
            f.unlink()


def run_demo(
    config_path: str,
    workdir: str = ".demo",
    out: str | None = None,
    reset: bool = False,
    simulate_new_lead: bool = False,
) -> int:
    cfg = load_config(config_path)
    work = Path(workdir)
    if not work.is_absolute():
        work = cfg.base_dir / work
    sample = cfg.base_dir / str((cfg.raw.get("demo") or {}).get("sample_csv") or "data/sample_leads.csv")
    sheet = work / "leads_sheet.csv"
    db_path = work / "leads.db"
    out_dir = Path(out) if out else work / "received"
    if not out_dir.is_absolute():
        out_dir = Path.cwd() / out_dir

    print("== lead-intake demo ==")
    if reset and work.exists():
        for name in ("leads_sheet.csv", "leads.db", "leads.lock"):
            (work / name).unlink(missing_ok=True)
        print(f"Reset: removed previous demo state in {work.name}/")
    work.mkdir(parents=True, exist_ok=True)
    if not sheet.exists():
        shutil.copyfile(sample, sheet)
        print(f"Fresh demo sheet: copied {sample.relative_to(cfg.base_dir).as_posix()} -> {work.name}/{sheet.name}")
    else:
        print(f"Re-using demo state in {work.name}/ (add --reset to start over)")
    if simulate_new_lead:
        print(f"Simulated a new form submission: {_append_simulated_lead(sheet)}")

    out_dir.mkdir(parents=True, exist_ok=True)
    _clear_generated(out_dir)

    cfg.source_type, cfg.csv_path, cfg.database_path = "csv", sheet, db_path
    with SmtpSink(out_dir=out_dir) as sink:
        cfg.smtp = SmtpConfig(host=sink.host, port=sink.port)
        print(f"Local SMTP server listening on {sink.host}:{sink.port} (mail is saved, never relayed)")
        print()
        with RunLock(db_path.with_suffix(".lock")), Store(db_path) as store:
            result = run_once(cfg, CsvSource(sheet, cfg.columns), store, SmtpNotifier(cfg.smtp), log=print)
            received = list(sink.received)

            print(result.summary())
            for err in result.errors:
                print(f"  ! {err}")
            print()
            print(f"Emails received by the local SMTP server: {len(received)}")
            for mail in received:
                print(f"  To: {', '.join(mail.rcpt_tos)}")
                print(f"    Subject: {mail.message['Subject']}")
                print(f"    Saved:   {mail.eml_path.name if mail.eml_path else '-'}"
                      f" / {mail.html_path.name if mail.html_path else '-'}")
            print()
            print(f"SQLite ({db_path.name}): {store.count_leads()} leads stored")
            for r in store.rows(
                "SELECT status, notify_state, COUNT(*) AS n FROM leads GROUP BY status, notify_state ORDER BY status"
            ):
                print(f"  status={r['status']:<13} notify={r['notify_state']:<8} {r['n']}")
            print("  Highest-priority leads:")
            for r in store.rows(
                "SELECT id, name, service, budget_value, priority, owner FROM leads WHERE status='new' "
                "ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, budget_value DESC LIMIT 5"
            ):
                budget = f"{r['budget_value']:,.0f}" if r["budget_value"] is not None else "-"
                print(f"    {r['id']}  {r['priority']:<6} {r['name']:<22} {r['service']:<18} {budget:>8}  -> {r['owner']}")
            print("  Runs:")
            for r in store.rows(
                "SELECT id, started_at, status, rows_seen, new_rows, emails_sent, leads_notified FROM runs ORDER BY id"
            ):
                print(
                    f"    #{r['id']} {r['started_at']} {r['status']:<7} rows={r['rows_seen']} "
                    f"new={r['new_rows']} emails={r['emails_sent']} leads_notified={r['leads_notified']}"
                )

            shutil.copyfile(sheet, out_dir / "sheet_after_run.csv")
            _export(store, "SELECT * FROM leads ORDER BY source_row", out_dir / "db_leads.csv")
            _export(store, "SELECT * FROM runs ORDER BY id", out_dir / "db_runs.csv")
    print()
    try:
        shown = out_dir.relative_to(Path.cwd())
    except ValueError:
        shown = out_dir
    print(f"Saved emails and exports to: {shown}")
    print("SMTP server stopped.")
    return 0 if result.status == "ok" else 1
