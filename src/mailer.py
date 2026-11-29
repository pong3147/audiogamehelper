"""Multipart (plain-text + semantic HTML) email sender with optional audio attachment."""

from __future__ import annotations

import mimetypes
import os
import smtplib
from abc import ABC, abstractmethod
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from src.renderer import RenderedDigest


class BaseMailer(ABC):
    """Abstract email delivery interface."""

    @abstractmethod
    def send(
        self,
        digest: RenderedDigest,
        *,
        attachments: Optional[list[Path]] = None,
    ) -> None:
        """Send a rendered digest email."""


def build_mime_message(
    *,
    from_email: str,
    to_email: str,
    digest: RenderedDigest,
    attachments: Optional[list[Path]] = None,
) -> EmailMessage:
    """Create an EmailMessage containing plain-text and HTML alternatives."""
    normalized_to = ", ".join(addr.strip() for addr in to_email.split(",") if addr.strip())
    msg = EmailMessage()
    msg["Subject"] = digest.subject
    msg["From"] = from_email
    msg["To"] = normalized_to
    msg.set_content(digest.text_body, subtype="plain", charset="utf-8")
    msg.add_alternative(digest.html_body, subtype="html", charset="utf-8")

    for file_path in attachments or []:
        if not file_path.is_file():
            continue
        mime_type, _ = mimetypes.guess_type(str(file_path))
        maintype, subtype = (mime_type or "application/octet-stream").split("/", 1)
        msg.add_attachment(
            file_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=file_path.name,
        )

    return msg


class SmtpMailer(BaseMailer):
    """SMTP delivery implementation using environment variables."""

    def __init__(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
        from_email: Optional[str] = None,
        to_email: Optional[str] = None,
    ) -> None:
        self.host = host or os.getenv("SMTP_HOST", "smtp.gmail.com")
        self.port = port if port is not None else int(os.getenv("SMTP_PORT", "587"))
        self.user = user or os.getenv("SMTP_USER", "")
        self.password = password or os.getenv("SMTP_PASSWORD", "")
        self.from_email = from_email or os.getenv("DIGEST_FROM_EMAIL") or self.user
        self.to_email = (
            to_email
            or os.getenv("DIGEST_TO_EMAIL")
            or os.getenv("RECEIVER_EMAIL", "")
        )

        if not self.user or not self.password or not self.to_email:
            raise ValueError(
                "SMTP_USER, SMTP_PASSWORD, and DIGEST_TO_EMAIL (or RECEIVER_EMAIL) environment variables are required."
            )

    def send(
        self,
        digest: RenderedDigest,
        *,
        attachments: Optional[list[Path]] = None,
    ) -> None:
        msg = build_mime_message(
            from_email=self.from_email,
            to_email=self.to_email,
            digest=digest,
            attachments=attachments,
        )
        if self.port == 465:
            with smtplib.SMTP_SSL(self.host, self.port, timeout=30) as server:
                server.login(self.user, self.password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=30) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(self.user, self.password)
                server.send_message(msg)


class MemoryMailer(BaseMailer):
    """In-memory mailer for unit and end-to-end tests."""

    def __init__(self) -> None:
        self.sent_digests: list[RenderedDigest] = []
        self.sent_attachments: list[list[Path]] = []

    def send(
        self,
        digest: RenderedDigest,
        *,
        attachments: Optional[list[Path]] = None,
    ) -> None:
        self.sent_digests.append(digest)
        self.sent_attachments.append(list(attachments or []))
