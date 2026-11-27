"""Build the digest email (HTML + plain text) and send it over SMTP."""

from __future__ import annotations

import html
import ipaddress
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from .config import PRIORITY_ORDER, Config, ConfigError, SmtpConfig
from .models import STATUS_DUPLICATE, STATUS_NEEDS_REVIEW, STATUS_NEW, Lead

_BADGE = {"high": "#b42318", "medium": "#b54708", "low": "#475467"}


@dataclass
class Digest:
    """Everything one owner needs to hear about in this run."""

    owner: str
    new: list[Lead] = field(default_factory=list)
    duplicates: list[Lead] = field(default_factory=list)
    needs_review: list[Lead] = field(default_factory=list)

    @property
    def leads(self) -> list[Lead]:
        return self.new + self.duplicates + self.needs_review

    @property
    def high(self) -> int:
        return sum(1 for lead in self.new if lead.priority == "high")


def build_digests(leads: list[Lead]) -> list[Digest]:
    by_owner: dict[str, Digest] = {}
    for lead in leads:
        digest = by_owner.setdefault(lead.owner, Digest(owner=lead.owner))
        if lead.status == STATUS_NEW:
            digest.new.append(lead)
        elif lead.status == STATUS_DUPLICATE:
            digest.duplicates.append(lead)
        elif lead.status == STATUS_NEEDS_REVIEW:
            digest.needs_review.append(lead)
    for digest in by_owner.values():
        digest.new.sort(key=lambda l: (-PRIORITY_ORDER[l.priority], -(l.budget_value or 0), l.lead_id))
        digest.duplicates.sort(key=lambda l: l.source_row)
        digest.needs_review.sort(key=lambda l: l.source_row)
    return [by_owner[k] for k in sorted(by_owner)]


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def render_subject(digest: Digest, cfg: Config) -> str:
    parts = []
    if digest.new:
        part = _plural(len(digest.new), "new lead")
        if digest.high:
            part += f" ({digest.high} high priority)"
        parts.append(part)
    if digest.duplicates:
        parts.append(_plural(len(digest.duplicates), "repeat inquiry", "repeat inquiries"))
    if digest.needs_review:
        parts.append(f"{len(digest.needs_review)} need review")
    return f"{cfg.subject_prefix} " + " | ".join(parts)


def _budget(lead: Lead) -> str:
    if lead.budget_value is not None:
        return f"{lead.budget_value:,.0f}" + (f" ({lead.budget_text})" if lead.budget_text else "")
    return lead.budget_text or "not given"


def _excerpt(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _row_ref(lead: Lead) -> str:
    return f"row {lead.source_row}"


def render_text(digest: Digest, cfg: Config) -> str:
    lines = [f"{cfg.business_name} - lead digest for {digest.owner}", ""]
    lines.append(
        f"New: {len(digest.new)} (high: {digest.high}) | Repeat inquiries: {len(digest.duplicates)}"
        f" | Need review: {len(digest.needs_review)}"
    )
    for lead in digest.new:
        lines += [
            "",
            f"[{lead.priority.upper()}] {lead.name} - {lead.service or 'service not given'} - budget {_budget(lead)}",
            f"  {lead.email} | {lead.phone or 'no phone'} | {lead.company or 'no company'}",
            f"  Submitted {lead.submitted_at_text} | {lead.lead_id} | {_row_ref(lead)}: {lead.source_link}",
        ]
        if lead.priority_reasons:
            lines.append("  Why: " + "; ".join(lead.priority_reasons))
        if lead.warnings:
            lines.append("  Check: " + "; ".join(lead.warnings))
        lines.append("  " + _excerpt(lead.message, cfg.message_excerpt_chars).replace("\n", " "))
    if digest.duplicates:
        lines += ["", "Repeat inquiries (same email within the dedupe window):"]
        for lead in digest.duplicates:
            lines.append(f"  {lead.name} <{lead.email}> - repeat of {lead.duplicate_of} - {_row_ref(lead)}")
    if digest.needs_review:
        lines += ["", "Need review (recorded, not routed):"]
        for lead in digest.needs_review:
            lines.append(f"  {_row_ref(lead)}: {'; '.join(lead.review_reasons)} - {lead.lead_id}")
    return "\n".join(lines) + "\n"


def _link(lead: Lead) -> str:
    link = lead.source_link
    label = f"Open {_row_ref(lead)}"
    if link.startswith(("http://", "https://")):
        return f'<a href="{html.escape(link)}" style="color:#175cd3">{label}</a>'
    return f'<span style="color:#475467">{html.escape(link)}</span>'


def render_html(digest: Digest, cfg: Config) -> str:
    e = html.escape
    cards = []
    for lead in digest.new:
        color = _BADGE[lead.priority]
        reasons = "".join(f"<li>{e(r)}</li>" for r in lead.priority_reasons) or "<li>default priority</li>"
        warn = (
            f'<p style="margin:6px 0;color:#b54708"><b>Check:</b> {e("; ".join(lead.warnings))}</p>'
            if lead.warnings
            else ""
        )
        message = e(_excerpt(lead.message, cfg.message_excerpt_chars)).replace("\n", "<br>")
        cards.append(
            f"""<tr><td style="padding:12px 16px;border-top:1px solid #eaecf0">
<span style="display:inline-block;padding:2px 8px;border-radius:10px;background:{color};color:#fff;font-size:12px;font-weight:bold">{lead.priority.upper()}</span>
<b style="font-size:15px;margin-left:6px">{e(lead.name)}</b> <span style="color:#475467">{e(lead.company)}</span>
<table style="margin-top:6px;font-size:13px;color:#344054" cellpadding="2">
<tr><td>Service</td><td><b>{e(lead.service or "not given")}</b></td></tr>
<tr><td>Budget</td><td>{e(_budget(lead))}</td></tr>
<tr><td>Email</td><td><a href="mailto:{e(lead.email)}" style="color:#175cd3">{e(lead.email)}</a></td></tr>
<tr><td>Phone</td><td>{e(lead.phone or "not given")}</td></tr>
<tr><td>Submitted</td><td>{e(lead.submitted_at_text)}</td></tr>
<tr><td>Source</td><td>{_link(lead)} &middot; {e(lead.lead_id)}</td></tr>
</table>
<p style="margin:8px 0;padding:8px;background:#f9fafb;border-left:3px solid #d0d5dd;font-size:13px">{message}</p>
<div style="font-size:12px;color:#475467">Priority reasons:<ul style="margin:2px 0">{reasons}</ul></div>{warn}
</td></tr>"""
        )

    def simple_table(title: str, rows: list[str], header: str) -> str:
        if not rows:
            return ""
        return (
            f'<tr><td style="padding:12px 16px;border-top:1px solid #eaecf0"><b>{title}</b>'
            f'<table style="margin-top:6px;font-size:13px;border-collapse:collapse" cellpadding="4">'
            f'<tr style="background:#f2f4f7;text-align:left">{header}</tr>{"".join(rows)}</table></td></tr>'
        )

    dup_rows = [
        f"<tr><td>{e(l.name)}</td><td>{e(l.email)}</td><td>{e(l.duplicate_of or '')}</td><td>{_link(l)}</td></tr>"
        for l in digest.duplicates
    ]
    review_rows = [
        f"<tr><td>{_link(l)}</td><td>{e('; '.join(l.review_reasons))}</td>"
        f"<td>{e(l.raw.get('name', ''))} / {e(l.raw.get('email', ''))}</td></tr>"
        for l in digest.needs_review
    ]
    summary = (
        f"<b>{len(digest.new)}</b> new (<b>{digest.high}</b> high priority) &middot; "
        f"<b>{len(digest.duplicates)}</b> repeat inquiries &middot; <b>{len(digest.needs_review)}</b> need review"
    )
    return f"""<!doctype html>
<html><body style="margin:0;background:#f2f4f7;font-family:Arial,Helvetica,sans-serif;color:#101828">
<table width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:20px">
<table width="640" cellpadding="0" cellspacing="0" style="background:#fff;border:1px solid #eaecf0;border-radius:8px">
<tr><td style="padding:16px;background:#101828;color:#fff;border-radius:8px 8px 0 0">
<div style="font-size:12px;opacity:.8">{e(cfg.business_name)}</div>
<div style="font-size:18px;font-weight:bold">Lead digest for {e(digest.owner)}</div></td></tr>
<tr><td style="padding:12px 16px;font-size:14px">{summary}</td></tr>
{"".join(cards)}
{simple_table("Repeat inquiries (same email within the dedupe window)", dup_rows, "<th>Name</th><th>Email</th><th>Repeat of</th><th>Row</th>")}
{simple_table("Need review (recorded in the database, not routed)", review_rows, "<th>Row</th><th>Reason</th><th>As typed (name / email)</th>")}
<tr><td style="padding:12px 16px;border-top:1px solid #eaecf0;font-size:11px;color:#667085">
Sent automatically by lead-intake-automation. Each row is also marked in the sheet's Status column.</td></tr>
</table></td></tr></table></body></html>
"""


def build_message(digest: Digest, cfg: Config, run_id: int | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = cfg.mail_from
    msg["To"] = digest.owner
    msg["Subject"] = render_subject(digest, cfg)
    msg["Date"] = formatdate(localtime=True)
    domain = parseaddr(cfg.mail_from)[1].partition("@")[2] or "localhost"
    msg["Message-ID"] = make_msgid(domain=domain)
    msg["X-Lead-Ids"] = ", ".join(l.lead_id for l in digest.leads)
    if run_id is not None:
        msg["X-Lead-Intake-Run"] = str(run_id)
    msg.set_content(render_text(digest, cfg))
    msg.add_alternative(render_html(digest, cfg), subtype="html")
    return msg


def _is_loopback(host: str) -> bool:
    name = host.strip().strip("[]").lower()
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def check_smtp_security(smtp: SmtpConfig) -> None:
    """Refuse to send a password over an unencrypted connection to another machine."""
    if smtp.username and not (smtp.starttls or smtp.use_ssl) and not _is_loopback(smtp.host):
        raise ConfigError(
            f"refusing to log in to SMTP server {smtp.host}:{smtp.port} without encryption: "
            "set notify.smtp.starttls (usually port 587) or notify.smtp.use_ssl (usually port 465) "
            "to true, or leave username empty if the server needs no login"
        )


class SmtpNotifier:
    def __init__(self, smtp: SmtpConfig) -> None:
        check_smtp_security(smtp)
        self.smtp = smtp

    def send(self, msg: EmailMessage) -> None:
        s = self.smtp
        check_smtp_security(s)
        if s.use_ssl:
            client: smtplib.SMTP = smtplib.SMTP_SSL(
                s.host, s.port, timeout=s.timeout, context=ssl.create_default_context()
            )
        else:
            client = smtplib.SMTP(s.host, s.port, timeout=s.timeout)
        with client:
            if s.starttls and not s.use_ssl:
                client.starttls(context=ssl.create_default_context())
            if s.username:
                client.login(s.username, s.password)
            client.send_message(msg)
