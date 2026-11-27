from pathlib import Path

import pytest
from conftest import ROOT

from lead_intake.config import ConfigError, build_config, load_config


def test_shipped_config_loads():
    cfg = load_config(ROOT / "config.yaml")
    assert cfg.source_type == "csv" and cfg.dedupe_window_days == 30
    assert [r.name for r in cfg.priority_rules][:2] == ["large job", "urgent wording"]
    assert cfg.owners_by_service["roof repair"] == "exteriors@example.com"
    assert cfg.canonical_services["kitchen remodel"] == "Kitchen remodel"


def _minimal(**extra):
    data = {
        "source": {"type": "csv", "csv": {"path": "x.csv"}},
        "routing": {"default_owner": "office@example.com"},
        "notify": {"from": "bot@example.com", "smtp": {"host": "${T_SMTP_HOST:-127.0.0.1}", "port": "${T_PORT:-2525}"}},
    }
    data.update(extra)
    return data


def test_env_expansion_with_defaults(monkeypatch):
    monkeypatch.delenv("T_SMTP_HOST", raising=False)
    monkeypatch.setenv("T_PORT", "587")
    cfg = build_config(_minimal(), Path("/project"))
    assert cfg.smtp.host == "127.0.0.1" and cfg.smtp.port == 587
    assert cfg.csv_path == Path("/project") / "x.csv"


def test_missing_required_env_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("T_REQUIRED", raising=False)
    data = _minimal()
    data["notify"]["from"] = "${T_REQUIRED}"
    with pytest.raises(ConfigError, match="T_REQUIRED"):
        build_config(data, Path("."))


def test_bad_priority_is_rejected():
    with pytest.raises(ConfigError, match="low/medium/high"):
        build_config(_minimal(priority={"rules": [{"priority": "urgent!"}]}), Path("."))
