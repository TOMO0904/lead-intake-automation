"""Real SMTP round trips against the local aiosmtpd server (127.0.0.1 only)."""

from __future__ import annotations

import shutil

from conftest import ROOT

from lead_intake.config import SmtpConfig
from lead_intake.demo import run_demo
from lead_intake.notify import SmtpNotifier
from lead_intake.pipeline import run_once
from lead_intake.smtp_sink import SmtpSink, free_port
from lead_intake.sources import CsvSource
from lead_intake.store import Store


def test_digest_is_delivered_to_local_smtp(cfg, tmp_path):
    out = tmp_path / "mail"
    with SmtpSink(out_dir=out) as sink:
        cfg.smtp = SmtpConfig(host=sink.host, port=sink.port)
        with Store(cfg.database_path) as store:
            r = run_once(cfg, CsvSource(cfg.csv_path, cfg.columns), store, SmtpNotifier(cfg.smtp), log=lambda *_: None)
        received = list(sink.received)

    assert r.emails_sent == 3 and len(received) == 3
    kitchens = [m for m in received if m.rcpt_tos == ["kitchens@example.com"]][0]
    msg = kitchens.message
    assert msg["From"] == "Lead Intake Bot <lead-bot@example.com>"
    assert msg["Subject"] == "[Leads] 12 new leads (6 high priority) | 2 repeat inquiries"
    html = msg.get_body(preferencelist=("html",)).get_content()
    assert "Sebastian Moore" in html and "HIGH" in html and "leads_sheet.csv#row=41" in html
    assert len(msg["X-Lead-Ids"].split(", ")) == 14
    assert kitchens.eml_path.exists() and kitchens.html_path.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_smtp_down_marks_failed_then_retries(cfg):
    cfg.smtp = SmtpConfig(host="127.0.0.1", port=free_port(), timeout=2)  # nothing listening
    with Store(cfg.database_path) as store:
        r1 = run_once(cfg, CsvSource(cfg.csv_path, cfg.columns), store, SmtpNotifier(cfg.smtp), log=lambda *_: None)
    assert r1.status == "partial" and r1.emails_sent == 0 and r1.notify_failed == 40

    with SmtpSink() as sink:
        cfg.smtp = SmtpConfig(host=sink.host, port=sink.port)
        with Store(cfg.database_path) as store:
            r2 = run_once(cfg, CsvSource(cfg.csv_path, cfg.columns), store, SmtpNotifier(cfg.smtp), log=lambda *_: None)
            assert store.count_leads() == 40
        assert len(sink.received) == 3
    assert r2.new_rows == 0 and r2.retried == 40 and r2.status == "ok"


def test_demo_command_twice_is_idempotent(tmp_path, capsys):
    project = tmp_path / "project"
    (project / "data").mkdir(parents=True)
    shutil.copyfile(ROOT / "config.yaml", project / "config.yaml")
    shutil.copyfile(ROOT / "data" / "sample_leads.csv", project / "data" / "sample_leads.csv")
    out1, out2 = tmp_path / "out1", tmp_path / "out2"

    assert run_demo(str(project / "config.yaml"), out=str(out1)) == 0
    first = capsys.readouterr().out
    assert "Emails received by the local SMTP server: 3" in first
    assert "40 leads stored" in first
    assert len(list(out1.glob("email-*.eml"))) == 3 and len(list(out1.glob("email-*.html"))) == 3

    assert run_demo(str(project / "config.yaml"), out=str(out2)) == 0
    second = capsys.readouterr().out
    assert "40 already processed, 0 new" in second
    assert "Emails received by the local SMTP server: 0" in second
    assert "40 leads stored" in second
    assert list(out2.glob("email-*")) == []

    assert run_demo(str(project / "config.yaml"), out=str(out2), simulate_new_lead=True) == 0
    third = capsys.readouterr().out
    assert "1 new -> 1 leads" in third and "Emails received by the local SMTP server: 1" in third
    assert "41 leads stored" in third
