"""CLI behaviour that schedulers depend on: exit codes and one-line errors."""

from __future__ import annotations

import shutil
import sqlite3

import pytest
from conftest import ROOT, SAMPLE
from gspread.exceptions import GSpreadException

from lead_intake import cli
from lead_intake.config import ConfigError, SmtpConfig
from lead_intake.notify import SmtpNotifier, check_smtp_security


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A copy of the shipped config with the demo sheet in place, run from that folder."""
    shutil.copyfile(ROOT / "config.yaml", tmp_path / "config.yaml")
    (tmp_path / ".demo").mkdir()
    shutil.copyfile(SAMPLE, tmp_path / ".demo" / "leads_sheet.csv")
    for name in ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_STARTTLS", "SMTP_USE_SSL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


# --- no password over a plain connection to another machine -----------------


def test_plain_login_to_remote_server_is_refused():
    smtp = SmtpConfig(host="smtp.example.com", port=25, username="bot", password="secret")
    with pytest.raises(ConfigError, match="without encryption"):
        SmtpNotifier(smtp)


@pytest.mark.parametrize(
    "smtp",
    [
        SmtpConfig(host="smtp.example.com", port=587, username="bot", password="x", starttls=True),
        SmtpConfig(host="smtp.example.com", port=465, username="bot", password="x", use_ssl=True),
        SmtpConfig(host="smtp.example.com", port=25),  # no login at all
        SmtpConfig(host="127.0.0.1", username="bot", password="x"),
        SmtpConfig(host="::1", username="bot", password="x"),
        SmtpConfig(host="localhost", username="bot", password="x"),
    ],
)
def test_allowed_smtp_settings(smtp):
    check_smtp_security(smtp)  # does not raise


def test_run_stops_before_touching_anything_when_plain_login_is_configured(project, monkeypatch, capsys):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USERNAME", "bot")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")

    assert cli.main(["run", "--config", "config.yaml"]) == cli.EXIT_CONFIG
    assert cli.main(["run", "--config", "config.yaml", "--dry-run"]) == cli.EXIT_CONFIG
    err = capsys.readouterr().err
    assert "without encryption" in err and "secret" not in err
    assert not (project / ".demo" / "leads.db").exists()
    assert not (project / ".demo" / "leads.lock").exists()


# --- runtime failures: one line on stderr, exit code 1 ------------------------


@pytest.mark.parametrize(
    "exc",
    [
        sqlite3.OperationalError("database is locked"),
        ConnectionError("Connection refused"),
        GSpreadException("APIError: [503]: The service is currently unavailable."),
    ],
)
def test_runtime_errors_are_one_line_with_exit_code_1(project, monkeypatch, capsys, exc):
    def boom(*args, **kwargs):
        raise exc

    monkeypatch.setattr(cli, "run_once", boom)
    assert cli.main(["run", "--config", "config.yaml"]) == cli.EXIT_PARTIAL
    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert lines == [f"error: {type(exc).__name__}: {exc}"]
    assert "Traceback" not in captured.err
    assert not (project / ".demo" / "leads.lock").exists()  # lock released


def test_missing_sheet_file_is_a_config_error(project, capsys):
    (project / ".demo" / "leads_sheet.csv").unlink()
    assert cli.main(["run", "--config", "config.yaml"]) == cli.EXIT_CONFIG
    assert "error:" in capsys.readouterr().err
