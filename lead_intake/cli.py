"""Command line entry point: ``python -m lead_intake <command>``."""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time

from .config import ConfigError, load_config
from .lock import LockBusy, RunLock
from .notify import SmtpNotifier, check_smtp_security
from .pipeline import run_once
from .sources import source_from_config
from .store import Store

EXIT_OK, EXIT_PARTIAL, EXIT_CONFIG, EXIT_BUSY = 0, 1, 2, 3


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    check_smtp_security(cfg.smtp)
    source = source_from_config(cfg)
    if args.dry_run:
        with Store(cfg.database_path, read_only=True) as store:
            result = run_once(cfg, source, store, None, dry_run=True)
        print(result.summary())
        for msg in result.messages:
            print("\n" + "=" * 72)
            print(f"To: {msg['To']}\nSubject: {msg['Subject']}\n")
            print(msg.get_body(preferencelist=("plain",)).get_content())
        return EXIT_OK

    notifier = SmtpNotifier(cfg.smtp)
    with RunLock(cfg.database_path.with_suffix(".lock"), cfg.lock_stale_minutes), Store(cfg.database_path) as store:
        result = run_once(cfg, source, store, notifier)
    print(result.summary())
    for err in result.errors:
        print(f"  ! {err}")
    return EXIT_OK if result.status == "ok" else EXIT_PARTIAL


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import run_demo

    return run_demo(args.config, workdir=args.workdir, out=args.out, reset=args.reset,
                    simulate_new_lead=args.simulate_new_lead)


def cmd_smtp_sink(args: argparse.Namespace) -> int:
    from .smtp_sink import SmtpSink

    with SmtpSink(host=args.host, port=args.port, out_dir=args.out) as sink:
        print(f"Local SMTP server on {sink.host}:{sink.port}, saving to {args.out}/ - Ctrl+C to stop")
        seen = 0
        try:
            while True:
                time.sleep(0.5)
                for mail in sink.received[seen:]:
                    print(f"received: to={','.join(mail.rcpt_tos)} subject={mail.message['Subject']}")
                seen = len(sink.received)
        except KeyboardInterrupt:
            print("stopping")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m lead_intake",
        description="Turn new form rows into clean, prioritised lead notifications.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="process new rows once (use from cron / Task Scheduler)")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--dry-run", action="store_true", help="show what would be sent; send and save nothing")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("demo", help="run the full flow locally with a built-in SMTP server")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--workdir", default=".demo", help="where the demo sheet and database live")
    p.add_argument("--out", default=None, help="folder for received emails and exports (default: .demo/received)")
    p.add_argument("--reset", action="store_true", help="start again from the original sample sheet")
    p.add_argument("--simulate-new-lead", action="store_true", help="append one new form submission first")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("smtp-sink", help="run a local SMTP server that saves mail to a folder")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8025)
    p.add_argument("--out", default="received")
    p.set_defaults(func=cmd_smtp_sink)
    return parser


def _runtime_errors() -> tuple[type[BaseException], ...]:
    """Errors that mean "could not finish this time" (exit 1), not a bad config."""
    errors: list[type[BaseException]] = [sqlite3.Error, OSError]  # OSError covers network errors
    try:
        from gspread.exceptions import GSpreadException

        errors.append(GSpreadException)
    except ImportError:
        pass
    try:
        from google.auth.exceptions import GoogleAuthError

        errors.append(GoogleAuthError)
    except ImportError:
        pass
    return tuple(errors)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except AttributeError:
            pass
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except LockBusy as exc:
        print(f"skipped: {exc}", file=sys.stderr)
        return EXIT_BUSY
    except _runtime_errors() as exc:
        detail = " ".join(str(exc).split()) or "no details"
        print(f"error: {type(exc).__name__}: {detail}", file=sys.stderr)
        return EXIT_PARTIAL
