"""Load and validate config.yaml.

Strings may reference environment variables as ``${NAME}`` or
``${NAME:-default}``. A ``.env`` file next to the config file is loaded first
(existing environment variables win). Relative paths are resolved against the
directory that contains the config file.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

PRIORITY_ORDER = {"low": 0, "medium": 1, "high": 2}

DEFAULT_COLUMNS = {
    "submitted_at": "Timestamp",
    "name": "Full Name",
    "email": "Email",
    "phone": "Phone",
    "company": "Company",
    "service": "Service",
    "budget": "Budget",
    "message": "Message",
    # Columns written back by the automation (created if missing).
    "status": "Status",
    "lead_id": "Lead ID",
    "processed_at": "Processed At",
}


class ConfigError(ValueError):
    """Raised when config.yaml is missing a value or has a wrong type."""


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):

        def repl(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            env = os.environ.get(name)
            if env is None or env == "":
                if default is None:
                    raise ConfigError(f"environment variable {name} is not set")
                return default
            return env

        return _ENV_PATTERN.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


@dataclass
class PriorityRule:
    name: str
    priority: str
    budget_gte: float | None = None
    keywords_any: list[str] = field(default_factory=list)
    services_any: list[str] = field(default_factory=list)


@dataclass
class SmtpConfig:
    host: str = "localhost"
    port: int = 8025
    username: str = ""
    password: str = ""
    starttls: bool = False
    use_ssl: bool = False
    timeout: float = 20.0


@dataclass
class Config:
    base_dir: Path
    business_name: str
    source_type: str
    csv_path: Path | None
    gsheet: dict[str, Any]
    columns: dict[str, str]
    timestamp_formats: list[str]
    database_path: Path
    lock_stale_minutes: int
    dedupe_window_days: int
    default_country_code: str
    priority_rules: list[PriorityRule]
    priority_default: str
    default_owner: str
    owners_by_service: dict[str, str]
    canonical_services: dict[str, str]
    mail_from: str
    subject_prefix: str
    message_excerpt_chars: int
    smtp: SmtpConfig
    raw: dict[str, Any] = field(repr=False, default_factory=dict)


def _require(d: dict[str, Any], key: str, where: str) -> Any:
    if key not in d or d[key] in (None, ""):
        raise ConfigError(f"missing '{key}' in {where}")
    return d[key]


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def load_config(path: str | os.PathLike[str]) -> Config:
    config_path = Path(path).resolve()
    if not config_path.is_file():
        raise ConfigError(f"config file not found: {config_path}")
    base_dir = config_path.parent

    env_file = base_dir / ".env"
    if env_file.is_file():
        from dotenv import load_dotenv

        load_dotenv(env_file, override=False)

    with config_path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError("config root must be a mapping")
    return build_config(data, base_dir)


def build_config(data: dict[str, Any], base_dir: Path) -> Config:
    data = _expand_env(data)

    def resolve(p: str) -> Path:
        candidate = Path(p)
        return candidate if candidate.is_absolute() else (base_dir / candidate)

    source = _require(data, "source", "config")
    source_type = str(_require(source, "type", "source")).lower()
    if source_type not in {"csv", "gsheet"}:
        raise ConfigError("source.type must be 'csv' or 'gsheet'")
    csv_path = None
    if source_type == "csv":
        csv_path = resolve(_require(source.get("csv") or {}, "path", "source.csv"))
    gsheet = dict(source.get("gsheet") or {})
    if source_type == "gsheet":
        _require(gsheet, "spreadsheet_id", "source.gsheet")
        _require(gsheet, "worksheet", "source.gsheet")
        _require(gsheet, "service_account_file", "source.gsheet")
        gsheet["service_account_file"] = str(resolve(gsheet["service_account_file"]))

    columns = dict(DEFAULT_COLUMNS)
    columns.update({k: str(v) for k, v in (data.get("columns") or {}).items()})

    rules = []
    priority = data.get("priority") or {}
    for i, rule in enumerate(priority.get("rules") or []):
        level = str(_require(rule, "priority", f"priority.rules[{i}]")).lower()
        if level not in PRIORITY_ORDER:
            raise ConfigError(f"priority.rules[{i}].priority must be low/medium/high")
        rules.append(
            PriorityRule(
                name=str(rule.get("name") or f"rule_{i + 1}"),
                priority=level,
                budget_gte=float(rule["budget_gte"]) if rule.get("budget_gte") is not None else None,
                keywords_any=[str(k).lower() for k in rule.get("keywords_any") or []],
                services_any=[str(s).lower() for s in rule.get("services_any") or []],
            )
        )
    priority_default = str(priority.get("default") or "low").lower()
    if priority_default not in PRIORITY_ORDER:
        raise ConfigError("priority.default must be low/medium/high")

    routing = data.get("routing") or {}
    canonical_services = {}
    for name in list(data.get("services") or []) + list((routing.get("by_service") or {}).keys()):
        canonical_services.setdefault(str(name).strip().lower(), str(name).strip())
    notify = _require(data, "notify", "config")
    smtp_raw = notify.get("smtp") or {}
    smtp = SmtpConfig(
        host=str(smtp_raw.get("host") or "localhost"),
        port=int(smtp_raw.get("port") or 8025),
        username=str(smtp_raw.get("username") or ""),
        password=str(smtp_raw.get("password") or ""),
        starttls=_as_bool(smtp_raw.get("starttls", False)),
        use_ssl=_as_bool(smtp_raw.get("use_ssl", False)),
        timeout=float(smtp_raw.get("timeout") or 20),
    )

    database = data.get("database") or {}
    return Config(
        base_dir=base_dir,
        business_name=str(data.get("business_name") or "Your business"),
        source_type=source_type,
        csv_path=csv_path,
        gsheet=gsheet,
        columns=columns,
        timestamp_formats=list(
            data.get("timestamp_formats")
            or ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M"]
        ),
        database_path=resolve(str(database.get("path") or "leads.db")),
        lock_stale_minutes=int(database.get("lock_stale_minutes") or 30),
        dedupe_window_days=int((data.get("dedupe") or {}).get("window_days") or 30),
        default_country_code=str((data.get("phone") or {}).get("default_country_code") or "1"),
        priority_rules=rules,
        priority_default=priority_default,
        default_owner=str(_require(routing, "default_owner", "routing")),
        owners_by_service={str(k).strip().lower(): str(v) for k, v in (routing.get("by_service") or {}).items()},
        canonical_services=canonical_services,
        mail_from=str(_require(notify, "from", "notify")),
        subject_prefix=str(notify.get("subject_prefix") or "[Leads]"),
        message_excerpt_chars=int(notify.get("message_excerpt_chars") or 280),
        smtp=smtp,
        raw=data,
    )
