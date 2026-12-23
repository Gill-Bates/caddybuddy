#!/usr/bin/env python3
#
# app/utils/mail_templates.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Render the PIN and SMTP-test mails and assemble the MIME message; no database access."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path
from typing import Literal

from gillbates_auth_toolkit import is_wellformed_login_code
from gillbates_smtp_client import from_header_value, sanitize_header
from jinja2 import Environment, FileSystemLoader, StrictUndefined

__all__ = ["RenderedMail", "build_mail_message", "render_mail_pin", "render_smtp_test"]

_TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates" / "email"
_SUBJECT_PREFIX = "Subject:"

# The HTML environment escapes every value; the text environment must not, or "&" would show as "&amp;".
_HTML_ENV = Environment(
    loader=FileSystemLoader(_TEMPLATE_DIR), autoescape=True, undefined=StrictUndefined
)
_TEXT_ENV = Environment(
    loader=FileSystemLoader(_TEMPLATE_DIR), autoescape=False, undefined=StrictUndefined
)


@dataclass(frozen=True, slots=True)
class RenderedMail:
    """Subject plus both bodies; the repr hides them because they carry the PIN."""

    subject: str = field(repr=False)
    html: str = field(repr=False)
    text: str = field(repr=False)

    def __repr__(self) -> str:
        return "RenderedMail(<redacted>)"


def _render(name: str, **context: object) -> RenderedMail:
    html = _HTML_ENV.get_template(f"{name}.html").render(**context)
    first_line, _, body = (
        _TEXT_ENV.get_template(f"{name}.txt").render(**context).partition("\n")
    )
    if not first_line.startswith(_SUBJECT_PREFIX):
        raise ValueError(f"Mail template {name}.txt must start with a Subject line")
    subject = sanitize_header(first_line.removeprefix(_SUBJECT_PREFIX).strip())
    return RenderedMail(subject=subject, html=html, text=body)


def render_mail_pin(
    *,
    purpose: Literal["login", "enroll"],
    username: str,
    code: str,
    expires_minutes: int,
) -> RenderedMail:
    """Render the PIN mail for a sign-in or an enrollment confirmation."""
    if purpose not in ("login", "enroll"):
        raise ValueError(f"Unknown mail PIN purpose: {purpose!r}")
    if not is_wellformed_login_code(code, 6):
        raise ValueError("The mail PIN must be exactly 6 ASCII digits")
    if expires_minutes < 1:
        raise ValueError("expires_minutes must be at least 1")
    return _render(
        "mail_pin",
        purpose=purpose,
        username=sanitize_header(username),
        code=code,
        expires_minutes=expires_minutes,
    )


def render_smtp_test() -> RenderedMail:
    """Render the message that proves the SMTP settings work."""
    return _render("smtp_test")


def build_mail_message(
    rendered: RenderedMail, *, sender_name: str, sender_address: str, recipient: str
) -> EmailMessage:
    """Build a text-first multipart/alternative message with single-line headers."""
    message = EmailMessage()
    message["From"] = from_header_value(sender_name, sender_address)
    message["To"] = sanitize_header(recipient)
    message["Subject"] = rendered.subject
    message["Date"] = format_datetime(datetime.now(UTC))
    message["Message-ID"] = make_msgid(
        domain=sanitize_header(sender_address).rpartition("@")[2] or None
    )
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(rendered.text)
    message.add_alternative(rendered.html, subtype="html")
    return message
