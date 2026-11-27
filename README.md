# lead-intake-automation

[日本語版 README](README.ja.md)

Turn raw web-form inquiries in a spreadsheet into clean, prioritised lead
notifications, without double-sending anything when the job runs again.

The example business is fictional ("Cedar Lane Home Services", a small
remodeling and repair company). All names, emails (`@example.com`) and phone
numbers (555 range) in this repository are made up.

## Problem

A small service business collects inquiries through a web form that drops rows
into a Google Sheet. Someone has to read the sheet every day, fix typos in names
and emails, notice the repeat customer who wrote twice, decide which job is
worth calling back first, and forward it to the right person. Rows get missed,
or the same lead is chased twice.

## What it does

Each run (`python -m lead_intake run`) does the following for rows it has not
handled before:

1. **Detects new rows**, using a fingerprint of the row plus the `Lead ID` it
   wrote back last time (so a row edited later by staff is not treated as new).
2. **Cleans and validates**: trims whitespace, fixes ALL-CAPS / all-lowercase
   names (`marcus   reyes` -> `Marcus Reyes`), lowercases and checks emails,
   formats phone numbers (`312.555.0103` -> `+1 (312) 555-0103`), turns budgets
   such as `$35,000 - $45,000`, `5k-8k` or `2500` into a number, and matches
   service names ignoring case.
3. **Finds repeat inquiries**: same email within N days (default 30) of an
   earlier contact. They are linked to the original lead and sent to its owner.
4. **Scores priority** with rules in `config.yaml` (budget thresholds, keywords
   such as "leak" or "urgent", service names). The email shows which rules
   matched.
5. **Emails each owner one HTML digest** (with a plain-text part): priority,
   contact details, budget, why it was ranked that way, and a link to the
   original row.
6. **Stores every lead in SQLite** (`leads` table) and records the run
   (`runs` table).
7. **Writes a status back to the sheet**: `Notified (high)`,
   `Duplicate of L-…`, `Needs review: invalid email '…'`, plus `Lead ID` and
   `Processed At` columns.

Rows that fail validation (missing name, bad email, unreadable date) are **not
dropped**: they are stored as `needs_review`, written back as such, and counted
in the office digest.

```mermaid
flowchart LR
    A[Sheet / CSV rows] --> B{Seen before?<br/>fingerprint or Lead ID}
    B -- yes --> Z[skip]
    B -- no --> C[Clean & validate]
    C -- invalid --> R[needs_review]
    C -- valid --> D{Same email<br/>within 30 days?}
    D -- yes --> P[duplicate<br/>owner of original lead]
    D -- no --> E[Priority rules<br/>+ owner routing]
    R --> S[(SQLite: leads<br/>notify_state = pending)]
    P --> S
    E --> S
    S --> M[One HTML digest per owner<br/>via SMTP]
    M -- accepted --> N[mark sent]
    M -- failed --> F[mark failed<br/>retried next run]
    N --> W[Write Status / Lead ID<br/>back to the row]
    F --> W
```

**Running it again is safe.** A lead is saved as `pending` before any email is
sent and marked `sent` only after the SMTP server accepts the message. The next
run skips rows it already knows, re-sends only leads still `pending` or
`failed`, and retries any write-back to the sheet that did not finish. A lock file
stops two runs from overlapping. `--dry-run` shows the emails without sending
or saving anything.

## Quick start

Requires Python 3.10–3.13. Developed and tested on Python 3.13 (Windows 11).
Everything is installed into a local `.venv` folder. The demo makes no network connections: mail goes to an SMTP server
that the demo starts on `127.0.0.1` and stops afterwards.

**Windows (PowerShell)**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m lead_intake demo
.\.venv\Scripts\python.exe -m lead_intake demo
```

(No `py` launcher? Use `python -m venv .venv` for the first line.)

**macOS / Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/python -m lead_intake demo
.venv/bin/python -m lead_intake demo
```

The first `demo` copies `data/sample_leads.csv` (40 rows) to
`.demo/leads_sheet.csv`, which stands in for the Google Sheet. It then processes
the rows, shows the emails the local SMTP server received, and prints what is in
the database. The second `demo` shows that nothing is sent or stored twice.

`requirements-dev.txt` adds pytest to the runtime dependencies in
`requirements.txt`; a machine that only runs the job needs `requirements.txt`.

Each `demo` run replaces the files in `.demo/received/` with that run's output.
After the first run the folder holds the 3 emails (`.eml` and `.html`) plus
`sheet_after_run.csv`, `db_leads.csv` and `db_runs.csv`. The second run sends
no email, so afterwards only the 3 CSV files are left. Copies of both runs are in
`sample_output/python/run1/` and `run2/`; add `--out <folder>` to keep a run's
files somewhere else.

Useful options:

```bash
python -m lead_intake demo --simulate-new-lead   # add one new form row, then process it
python -m lead_intake demo --reset               # start over from the sample sheet
```

### Try the scheduled `run` command on the demo sheet

`config.yaml` points `run` at the demo sheet and database in `.demo/`, so run
`demo` once first. Then start a local SMTP server in one terminal, and in a
second terminal add one new form row, preview it, and process it.

**Windows (PowerShell)**

```powershell
# terminal 1 (Ctrl+C to stop); mail is saved to received\
.\.venv\Scripts\python.exe -m lead_intake smtp-sink --port 8025 --out received
```

```powershell
# terminal 2
Add-Content -Path .demo\leads_sheet.csv -Value '2026-11-27 10:00:00,Nora Quinn,nora.quinn@example.com,312-555-0190,,Roof repair,"$12,000",Our garage roof is leaking.'
.\.venv\Scripts\python.exe -m lead_intake run --config config.yaml --dry-run
.\.venv\Scripts\python.exe -m lead_intake run --config config.yaml
.\.venv\Scripts\python.exe -m lead_intake run --config config.yaml
```

**macOS / Linux**

```bash
# terminal 1 (Ctrl+C to stop); mail is saved to received/
.venv/bin/python -m lead_intake smtp-sink --port 8025 --out received
```

```bash
# terminal 2
echo '2026-11-27 10:00:00,Nora Quinn,nora.quinn@example.com,312-555-0190,,Roof repair,"$12,000",Our garage roof is leaking.' >> .demo/leads_sheet.csv
.venv/bin/python -m lead_intake run --config config.yaml --dry-run
.venv/bin/python -m lead_intake run --config config.yaml
.venv/bin/python -m lead_intake run --config config.yaml
```

The dry run prints the one email it would send and changes nothing. The first
`run` sends 1 email (`[Leads] 1 new lead (1 high priority)` to
`exteriors@example.com`) and writes `Notified (high)` back to the new row. The
second `run` finds nothing new and sends 0 emails.
`python -m lead_intake demo --simulate-new-lead` does the same thing in one
command, using the demo's own SMTP server instead of `smtp-sink`.

## Sample input → output

Excerpts from real runs. The full files are in [`sample_output/`](sample_output/).

**Input** (`data/sample_leads.csv`, 4 of 40 rows):

```csv
Timestamp,Full Name,Email,Phone,Company,Service,Budget,Message
2026-11-02 09:40:05,  marcus   reyes ,MARCUS.REYES@EXAMPLE.COM,312-555-0102,,Painting,2500,Exterior trim and front door painting.
11/02/2026 13:05:47,HANNAH O'CONNOR,hannah.oconnor@example.com,312.555.0103,,Bathroom remodel,5k-8k,Small guest bathroom: new tile and vanity.
2026-11-03 07:55:10,Daniel Kim,daniel.kim@example,555-0104,,Roof repair,,Some shingles came off in last week's storm.
2026-11-04 08:03:59,Aisha Rahman,aisha.rahman@example.com,7735550107,,Roof repair,not sure,Water is leaking through the ceiling in the upstairs bedroom when it rains.
```

The people and the company names in the sample (Marquez Bistro, Clarke Dental
and the others) are fictional as well.

**First run** (`sample_output/python/run1-console.txt`):

```text
Run #1: 40 rows read, 0 already processed, 40 new -> 30 leads, 6 need review, 4 duplicates | sent 3 email(s) covering 40 lead(s), 0 failed | sheet rows updated: 40 | status: ok

Emails received by the local SMTP server: 3
  To: exteriors@example.com
    Subject: [Leads] 12 new leads (4 high priority) | 2 repeat inquiries
  To: kitchens@example.com
    Subject: [Leads] 12 new leads (6 high priority) | 2 repeat inquiries
  To: office@example.com
    Subject: [Leads] 6 new leads (1 high priority) | 6 need review

SQLite (leads.db): 40 leads stored
  status=duplicate     notify=sent     4
  status=needs_review  notify=sent     6
  status=new           notify=sent     30
```

**Second run, same sheet** (`sample_output/python/run2-console.txt`):

```text
Run #2: 40 rows read, 40 already processed, 0 new -> 0 leads, 0 need review, 0 duplicates | sent 0 email(s) covering 0 lead(s), 0 failed | sheet rows updated: 0 | status: ok

Emails received by the local SMTP server: 0

SQLite (leads.db): 40 leads stored
```

**Email** (plain-text part of the exteriors digest; the HTML version is in
`sample_output/python/run1/email-01-exteriors-example-com.html`):

```text
[HIGH] Benjamin Ortiz - Roof repair - budget 22,000 ($22,000)
  benjamin.ortiz@example.com | +1 (646) 555-0116 | no company
  Submitted 2026-11-07 09:14 | L-D301B701F5 | row 18: leads_sheet.csv#row=18
  Why: high: large job (budget 22,000 >= 10,000); medium: mid-size job (budget 22,000 >= 3,000)
  Full roof replacement quote for a two-story house.

[HIGH] Aisha Rahman - Roof repair - budget not sure
  aisha.rahman@example.com | +1 (773) 555-0107 | no company
  Submitted 2026-11-04 08:03 | L-DA505FBF27 | row 9: leads_sheet.csv#row=9
  Why: high: urgent wording (keyword 'leaking')
  Water is leaking through the ceiling in the upstairs bedroom when it rains.
```

**Sheet after the run** (`sample_output/python/run1/sheet_after_run.csv`, new
columns at the end):

```csv
...,Message,Status,Lead ID,Processed At
...,Exterior trim and front door painting.,Notified (low),L-C04B501775,2026-11-27 17:33
...,Some shingles came off in last week's storm.,Needs review: invalid email 'daniel.kim@example',L-8EBE6DC06D,2026-11-27 17:33
```

The 40 sample rows contain: well-formed rows, messy formatting, 6 rows that need
review (invalid or missing email, missing name, unreadable date), 4 repeat
inquiries, one customer who wrote again after 45 days (treated as new), and
high-value jobs.

## Project structure

```text
lead_intake/
  cli.py              run / demo / smtp-sink commands
  config.py           YAML config, ${ENV_VAR} expansion, .env loading
  normalize.py        cleaning and validation (names, email, phone, budget, dates)
  rules.py            priority rules, repeat-inquiry check, owner routing
  pipeline.py         one run: detect -> clean -> dedupe -> store -> notify -> write back
  store.py            SQLite (leads, runs)
  notify.py           digest subject / text / HTML, SMTP sender
  lock.py             lock file so runs never overlap
  smtp_sink.py        local SMTP server that saves mail to files (demo and tests)
  demo.py             one-command demo
  sources/
    csv_source.py     CSV file as the "sheet"
    gsheet_source.py  Google Sheets via gspread + service account
tests/                pytest suite (fake Google Sheets client, local SMTP)
data/sample_leads.csv 40 fictional form rows
config.yaml           demo config (CSV + local SMTP)
config.gsheet.example.yaml  template for a real Google Sheet + SMTP provider
.env.example          environment variables used by the Google Sheets template
n8n/                  n8n versions of the same flow (see below)
sample_output/        output of the runs quoted in this README
```

## Configuration

Everything that differs between businesses is in `config.yaml`:

| Section | What it controls |
| --- | --- |
| `source` | `csv` (path) or `gsheet` (spreadsheet id, tab name, service account file) |
| `columns` | header text in your sheet for each field; `Status`, `Lead ID`, `Processed At` are added if missing |
| `services` | known service names; typed values are matched ignoring case |
| `timestamp_formats` | date formats to try (Google Forms US format is included) |
| `dedupe.window_days` | how many days counts as a repeat inquiry (default 30) |
| `phone.default_country_code` | country code assumed for numbers typed without `+` |
| `priority.rules` | rules with `budget_gte`, `keywords_any`, `services_any`; the highest matching priority wins |
| `routing` | owner email per service, plus `default_owner` |
| `notify` | sender, subject prefix, SMTP host / port / login / STARTTLS / SSL |
| `database.path` | SQLite file |

Values can come from environment variables: `${SMTP_PASSWORD}` or
`${SMTP_PORT:-587}`. A `.env` file next to the config file is loaded
automatically. Do not commit `.env`: it is in `.gitignore`.

When `notify.smtp.username` is set, `starttls` or `use_ssl` must be `true`:
the job refuses to send a login over an unencrypted connection unless the SMTP
server is on the same machine (`127.0.0.1`, `::1` or `localhost`).

Exit codes for schedulers:

| Code | Meaning |
| --- | --- |
| `0` | ok |
| `1` | finished with errors, or could not finish (for example SMTP down, or the sheet or database could not be reached). A one-line `error:` message is printed; unfinished work is retried on the next run. |
| `2` | configuration error (including a missing sheet file or an unencrypted SMTP login) |
| `3` | another run holds the lock |

## Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

87 tests, no network access, deterministic. They cover:

- cleaning rules (names, emails, phones, budgets, dates)
- priority rules, routing and the repeat-inquiry window
- no re-notification or re-insert on a second run, including a row edited after
  processing
- a failed email or failed sheet write-back being retried without duplicates
- dry run, and the lock file (including a lock left over from a crash)
- real delivery to the local aiosmtpd server, and SMTP being down and then
  recovering
- the Google Sheets source and write-back, using a **fake gspread client**
- the `demo` command run twice
- exit codes and one-line error messages of the `run` command, and the refusal
  to log in to a remote SMTP server without encryption

CI (`.github/workflows/ci.yml`) runs the suite on Ubuntu with Python 3.10, 3.11,
3.12 and 3.13.

## n8n version

`n8n/` contains the same flow as n8n workflows. It is a simplified port: the
Python version is the reference implementation.

| File | Status |
| --- | --- |
| `n8n/lead-intake-local.json` | Needs no credentials. Tested end to end (import and two executions) with n8n 2.49.7 on Node.js 24. |
| `n8n/lead-intake-google-sheets.json` | **Credentials required** (Google Sheets and SMTP). Tested up to import only; it has not been executed. |
| `n8n/local_inbox.py` | Small local HTTP server used by the local workflow (standard library only) |

The local workflow is: Manual Trigger → HTTP Request (reads the sample rows from
`local_inbox.py`) → Code (clean, validate, score, flag repeat inquiries) →
Remove Duplicates ("items processed in previous executions") → IF (valid row?)
→ Code (one digest per owner / review list) → HTTP Request (POST to
`local_inbox.py`, which saves each notification to a file).

To run it (Node.js 24 or newer is required by n8n 2.x). The n8n data folder is
kept inside the project in `.n8n-local/`, which is gitignored:

```powershell
# Windows PowerShell
$env:N8N_USER_FOLDER = "$PWD\.n8n-local"
npx --yes n8n@2.49.7 import:workflow --input=n8n/lead-intake-local.json
# terminal 1 (Ctrl+C to stop)
.\.venv\Scripts\python.exe n8n\local_inbox.py --csv data\sample_leads.csv --out .n8n-local\inbox
# terminal 2, with the same N8N_USER_FOLDER
npx --yes n8n@2.49.7 execute --id=leadIntakeLocal1
```

```bash
# macOS / Linux
export N8N_USER_FOLDER="$PWD/.n8n-local"
npx --yes n8n@2.49.7 import:workflow --input=n8n/lead-intake-local.json
.venv/bin/python n8n/local_inbox.py --csv data/sample_leads.csv --out .n8n-local/inbox &   # stop later with: kill %1
npx --yes n8n@2.49.7 execute --id=leadIntakeLocal1
```

Result of the two executions (`sample_output/n8n/`): the first run delivered 4
notifications (`exteriors` 12 new / 4 high / 2 repeat, `kitchens` 12 / 6 / 2,
`office` 6 / 1, and a review list of 6 rows). On the second run "Remove
Duplicates" passed 0 of 40 rows, so nothing was sent (condensed from
`run1-node-summary.txt` and `run2-node-summary.txt`):

```text
run 1:  Skip rows seen before  items out=[[40, 0]]   Valid row?  items out=[[34, 6]]
run 2:  Skip rows seen before  items out=[[0, 40]]   (no further nodes ran)
```

The deduplication history is kept in `.n8n-local/`. Delete that folder to
start over.

Tested on Windows 11 with Node.js 24.22.3, starting from an empty
`.n8n-local/`. The first `npx` call downloads n8n and can take several minutes.

## Limitations

- **Google Sheets and a real mail provider need your own credentials.** Reading
  and writing Google Sheets is tested with a fake gspread client that copies the
  parts of the API this code uses (`get_all_values`, `add_cols`,
  `batch_update`), not against a live sheet. A real sheet needs a Google Cloud
  service account (steps below), and a real mail provider needs its SMTP
  settings. The tests and the demo deliver mail only to a local SMTP server.
- Delivery is "at least once": if the process is killed after the SMTP server
  accepts a digest but before the database records it, that digest is sent
  again on the next run. Other failures do not cause duplicates.
- Repeat inquiries are matched by email only (not phone or name).
- Phone formatting is designed for North American numbers. Other numbers that
  start with `+` are kept as `+digits`. Anything else is kept as typed and flagged.
- Timestamps are used as typed (no time-zone conversion).
- It runs on a schedule and checks for new rows (polling), not instantly on each
  form submission. The whole sheet is read on every run. Performance on large
  sheets was not measured.
- Designed for one scheduled process with a local SQLite file. It is not built
  for several machines sharing one database.
- If the CSV file cannot be written (for example it is locked by another
  program), the run ends as `partial` and the write-back is retried next time.
  This is tested with a simulated error, not with Excel itself.
- The n8n local workflow checks for repeat inquiries only within one execution.
  It has no database (the Python version keeps history in SQLite). The Google
  Sheets workflow needs credentials and is tested up to import only.

## Adapting this to your workflow

**Your own columns, rules and people**: edit `columns`, `services`,
`priority.rules` and `routing` in `config.yaml`. Run with `--dry-run` to see the
emails before anything is sent.

**Connect a real Google Sheet** (needs a Google Cloud service account):

1. In Google Cloud Console, create a project and enable the **Google Sheets API**.
2. Create a **service account** and download a JSON key. Keep it outside the
   repository.
3. Share the sheet with the service account's email address as **Editor** (it
   writes the Status / Lead ID / Processed At columns).
4. `cp config.gsheet.example.yaml config.gsheet.yaml` and `cp .env.example .env`,
   then fill in `.env`: spreadsheet id (the long id in the sheet URL), tab name,
   key file path and SMTP settings. Both files are gitignored.
5. `python -m lead_intake run --config config.gsheet.yaml --dry-run`, then
   without `--dry-run`.

**Run it on a schedule** (example commands; replace the paths with yours):

```bash
# cron (Linux/macOS): every 10 minutes
*/10 * * * * cd /path/to/lead-intake-automation && .venv/bin/python -m lead_intake run --config config.gsheet.yaml >> lead-intake.log 2>&1
```

```powershell
# Windows Task Scheduler: every 10 minutes
schtasks /Create /SC MINUTE /MO 10 /TN "Lead intake" /TR "cmd /c cd /d C:\path\to\lead-intake-automation && .venv\Scripts\python.exe -m lead_intake run --config config.gsheet.yaml >> lead-intake.log 2>&1"
```

In the Task Scheduler GUI, set **Program** to `.venv\Scripts\python.exe` (full
path), **Arguments** to `-m lead_intake run --config config.gsheet.yaml`, and
**Start in** to the project folder. The lock file means overlapping runs are
safe: a second run exits with code 3.

**Ideas for extensions** (not included): Slack or Teams
messages instead of email, a CRM API instead of SQLite, matching repeat
inquiries by phone number, or Google Forms push notifications instead of
polling.

## License

MIT, see [LICENSE](LICENSE).
