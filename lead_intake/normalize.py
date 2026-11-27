"""Validation and clean-up rules for a single form submission.

Every function here is pure (no I/O) so the rules are easy to test and to
adjust for a different business.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime

_WS = re.compile(r"\s+")
_EMAIL = re.compile(
    r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
_EXTENSION = re.compile(r"\s*(?:ext\.?|extension|x|#)\s*(\d{1,6})\s*$", re.IGNORECASE)
_BUDGET_NUMBER = re.compile(r"(\d+(?:\.\d+)?)\s*([km])?(?![a-z])", re.IGNORECASE)
_CURRENCY = re.compile(r"us\$|usd|dollars?|eur|gbp|[$€£]", re.IGNORECASE)
_NAME_PARTICLES = {"van", "von", "de", "da", "del", "der", "di", "la", "le", "du", "dos", "das"}
_NO_BUDGET_WORDS = {"", "-", "n/a", "na", "none", "tbd", "unknown", "not sure", "?"}


def clean_text(value: str | None) -> str:
    """Trim and collapse runs of whitespace (including newlines) to one space."""
    return _WS.sub(" ", value or "").strip()


def clean_message(value: str | None) -> str:
    """Keep line breaks, but trim each line and drop repeated blank lines."""
    lines = [clean_text(line) for line in (value or "").replace("\r\n", "\n").split("\n")]
    out: list[str] = []
    for line in lines:
        if line == "" and (not out or out[-1] == ""):
            continue
        out.append(line)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def _cap(part: str) -> str:
    if not part:
        return part
    lower = part.lower()
    if lower.startswith("mc") and len(lower) > 2:
        return "Mc" + lower[2].upper() + lower[3:]
    return lower[0].upper() + lower[1:]


def format_name(value: str | None) -> str:
    """Fix ALL CAPS / all lowercase names; leave mixed-case names untouched.

    "  anna-marie   o'neil " -> "Anna-Marie O'Neil", "LUCAS VAN DER BERG" ->
    "Lucas van der Berg", but "DeShawn McKay" is kept exactly as typed.
    """
    name = clean_text(value)
    if not name or not (name.islower() or name.isupper()):
        return name
    words = []
    for i, word in enumerate(name.split(" ")):
        if i > 0 and word.lower() in _NAME_PARTICLES:
            words.append(word.lower())
            continue
        word = "-".join(_cap(p) for p in word.split("-"))
        word = "'".join(p if j == 0 else _cap(p) for j, p in enumerate(word.split("'")))
        words.append(word)
    return " ".join(words)


def normalize_email(value: str | None) -> tuple[str, bool]:
    """Return (cleaned email, is_valid)."""
    email = clean_text(value).lower()
    if email.startswith("mailto:"):
        email = email[len("mailto:") :]
    email = email.strip("<>").replace(" ", "")
    return email, bool(_EMAIL.match(email)) and ".." not in email


def normalize_phone(value: str | None, default_country_code: str = "1") -> tuple[str, bool]:
    """Return (formatted phone, ok). Empty input is ok (phone is optional).

    North American numbers become "+1 (555) 010-0147". Numbers typed with a
    leading "+" keep their country code. Anything else is returned cleaned but
    flagged so a person can look at it.
    """
    raw = clean_text(value)
    if not raw:
        return "", True
    extension = ""
    match = _EXTENSION.search(raw)
    if match and re.search(r"\d", raw[: match.start()]):
        extension = match.group(1)
        raw = raw[: match.start()]
    has_plus = raw.lstrip().startswith("+")
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00"):
        has_plus, digits = True, digits[2:]
    suffix = f" ext. {extension}" if extension else ""

    if (not has_plus and len(digits) == 10 and default_country_code == "1") or (
        len(digits) == 11 and digits.startswith("1") and (has_plus or default_country_code == "1")
    ):
        d = digits[-10:]
        return f"+1 ({d[:3]}) {d[3:6]}-{d[6:]}{suffix}", True
    if has_plus and 8 <= len(digits) <= 15:
        return f"+{digits}{suffix}", True
    if not has_plus and default_country_code != "1" and 6 <= len(digits) <= 12:
        return f"+{default_country_code}{digits.lstrip('0')}{suffix}", True
    return clean_text(value), False


def parse_budget(value: str | None) -> tuple[float | None, bool]:
    """Return (amount, understood). "$12,500" -> 12500, "5k-10k" -> 10000.

    For ranges the upper bound is used, because it is what decides whether the
    job is worth a fast reply. Currency symbols are ignored.
    """
    text = clean_text(value).lower()
    if text in _NO_BUDGET_WORDS:
        return None, True
    text = _CURRENCY.sub(" ", text.replace(",", ""))
    amounts = []
    for number, suffix in _BUDGET_NUMBER.findall(text):
        amount = float(number)
        if suffix.lower() == "k":
            amount *= 1_000
        elif suffix.lower() == "m":
            amount *= 1_000_000
        amounts.append(amount)
    if not amounts:
        return None, False
    return max(amounts), True


def parse_timestamp(value: str | None, formats: list[str]) -> datetime | None:
    text = clean_text(value)
    if not text:
        return None
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def source_key(values: dict[str, str]) -> str:
    """Stable fingerprint of a submission (ignores the columns we write back)."""
    parts = [
        clean_text(values.get("submitted_at")),
        clean_text(values.get("email")).lower(),
        clean_text(values.get("name")).lower(),
        clean_message(values.get("message")).lower(),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def lead_id_for(key: str) -> str:
    return "L-" + key[:10].upper()


@dataclass
class Normalized:
    submitted_at: datetime | None
    name: str
    email: str
    phone: str
    company: str
    service: str
    budget_text: str
    budget_value: float | None
    message: str
    review_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def normalize_values(values: dict[str, str], timestamp_formats: list[str], default_country_code: str) -> Normalized:
    """Apply every rule to one row and collect reasons a person must look at it."""
    review: list[str] = []
    warnings: list[str] = []

    submitted_raw = clean_text(values.get("submitted_at"))
    submitted_at = parse_timestamp(submitted_raw, timestamp_formats)
    if not submitted_raw:
        review.append("missing timestamp")
    elif submitted_at is None:
        review.append(f"unreadable timestamp '{submitted_raw}'")

    name = format_name(values.get("name"))
    if not name:
        review.append("missing name")
    elif re.search(r"[\d@]", name):
        warnings.append("name contains digits or '@'")

    email_raw = clean_text(values.get("email"))
    email, email_ok = normalize_email(email_raw)
    if not email_raw:
        review.append("missing email")
    elif not email_ok:
        review.append(f"invalid email '{email_raw}'")

    phone, phone_ok = normalize_phone(values.get("phone"), default_country_code)
    if not phone_ok:
        warnings.append(f"phone not recognised '{phone}'")

    budget_text = clean_text(values.get("budget"))
    budget_value, budget_ok = parse_budget(budget_text)
    if not budget_ok:
        warnings.append(f"budget not understood '{budget_text}'")

    message = clean_message(values.get("message"))
    if not message:
        warnings.append("empty message")

    return Normalized(
        submitted_at=submitted_at,
        name=name,
        email=email,
        phone=phone,
        company=clean_text(values.get("company")),
        service=clean_text(values.get("service")),
        budget_text=budget_text,
        budget_value=budget_value,
        message=message,
        review_reasons=review,
        warnings=warnings,
    )
