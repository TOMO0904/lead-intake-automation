"""A local SMTP server that accepts mail and saves it to disk (demo and tests).

Nothing is relayed anywhere: messages are kept in memory and, if an output
folder is given, written as .eml (the raw message) and .html (the HTML part).
"""

from __future__ import annotations

import re
import socket
import threading
from dataclasses import dataclass
from email import message_from_bytes, policy
from email.message import EmailMessage
from pathlib import Path

from aiosmtpd.controller import Controller


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


@dataclass
class ReceivedMail:
    mail_from: str
    rcpt_tos: list[str]
    message: EmailMessage
    eml_path: Path | None = None
    html_path: Path | None = None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "mail"


class _Handler:
    def __init__(self, out_dir: Path | None) -> None:
        self.out_dir = out_dir
        self.received: list[ReceivedMail] = []
        self._lock = threading.Lock()

    async def handle_DATA(self, server, session, envelope):  # noqa: N802 (aiosmtpd API)
        raw = envelope.original_content or envelope.content
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        msg = message_from_bytes(raw, policy=policy.default)
        mail = ReceivedMail(envelope.mail_from, list(envelope.rcpt_tos), msg)  # type: ignore[arg-type]
        with self._lock:
            n = len(self.received) + 1
            if self.out_dir is not None:
                self.out_dir.mkdir(parents=True, exist_ok=True)
                stem = f"email-{n:02d}-{_slug(envelope.rcpt_tos[0])}"
                mail.eml_path = self.out_dir / f"{stem}.eml"
                mail.eml_path.write_bytes(raw)
                html_part = msg.get_body(preferencelist=("html",))
                if html_part is not None:
                    mail.html_path = self.out_dir / f"{stem}.html"
                    mail.html_path.write_text(html_part.get_content(), encoding="utf-8")
            self.received.append(mail)
        return "250 Message accepted for delivery"


class SmtpSink:
    """Context manager: ``with SmtpSink(port=0) as sink: ... sink.port``."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0, out_dir: str | Path | None = None) -> None:
        self.host = host
        self.port = port or free_port(host)
        self.handler = _Handler(Path(out_dir) if out_dir else None)
        self.controller = Controller(self.handler, hostname=host, port=self.port)

    @property
    def received(self) -> list[ReceivedMail]:
        return self.handler.received

    def start(self) -> "SmtpSink":
        self.controller.start()
        return self

    def stop(self) -> None:
        self.controller.stop()

    def __enter__(self) -> "SmtpSink":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
