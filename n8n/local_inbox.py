"""Tiny local stand-in for "the sheet" and "the mailbox" used by the n8n demo workflow.

GET  /rows    -> the sample CSV as a JSON list of row objects (what a Google Sheets node returns)
POST /notify  -> saves the notification (JSON with to/subject/html) to the output folder
                 and appends one line to notifications.jsonl

Standard library only, single-threaded (requests are handled one at a time). Listens on
127.0.0.1 only. Stop with Ctrl+C.

    python n8n/local_inbox.py --csv data/sample_leads.csv --out .n8n-local/inbox
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def make_handler(csv_path: Path, out_dir: Path):
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, code: int, payload) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 (http.server naming)
            if self.path.rstrip("/") != "/rows":
                return self._reply(404, {"error": "not found"})
            with csv_path.open(newline="", encoding="utf-8-sig") as fh:
                rows = list(csv.DictReader(fh))
            self._reply(200, rows)

        def do_POST(self):  # noqa: N802
            if self.path.rstrip("/") != "/notify":
                return self._reply(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length) or b"{}")
            out_dir.mkdir(parents=True, exist_ok=True)
            count = len(list(out_dir.glob("notification-*.html"))) + 1
            slug = re.sub(r"[^a-z0-9]+", "-", str(data.get("to", "unknown")).lower()).strip("-")
            html_path = out_dir / f"notification-{count:02d}-{slug}.html"
            html_path.write_text(str(data.get("html", "")), encoding="utf-8")
            record = {
                "received_at": datetime.now().isoformat(timespec="seconds"),
                "to": data.get("to"),
                "subject": data.get("subject"),
                "lead_rows": data.get("lead_rows"),
                "file": html_path.name,
            }
            with (out_dir / "notifications.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
            print(f"received: {record['to']} | {record['subject']}", flush=True)
            self._reply(200, {"ok": True, "file": html_path.name})

        def log_message(self, *args):  # keep the console quiet
            pass

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", default="data/sample_leads.csv")
    parser.add_argument("--out", default=".n8n-local/inbox")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = HTTPServer(("127.0.0.1", args.port), make_handler(Path(args.csv), Path(args.out)))
    print(f"local inbox listening on http://127.0.0.1:{args.port} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
