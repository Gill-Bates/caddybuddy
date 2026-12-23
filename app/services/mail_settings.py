#!/usr/bin/env python3
#
# app/services/mail_settings.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""SMTP delivery settings, the mail PIN mode and the outgoing mail transport."""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import logging
import re
from dataclasses import dataclass, field
from hashlib import sha256

from gillbates_smtp_client import (
    LogSink,
    SendResult,
    SmtpConfig,
    SmtpConfigError,
    send_with_retry,
    validate_email,
)

from app.database.session import DbSession
from app.repositories.app_settings import app_settings_repository
from app.repositories.users import user_repository
from app.services.auth import decrypt_stored_secret, encrypt_stored_secret, mail_pin_key
from app.services.runtime_settings import MailPinMode, get_mail_pin_mode
from app.utils.mail_templates import RenderedMail, build_mail_message, render_smtp_test
from app.utils.ssllabs import mask_email

logger = logging.getLogger(__name__)

SMTP_SECURITY_MODES = ("starttls", "ssl")
_SOCKET_TIMEOUT_SECONDS = 10
_SEND_DEADLINE_SECONDS = 30
_MAX_REPLY_LENGTH = 200
_MAX_FIELD_LENGTH = 255
_MAX_HOST_LENGTH = 253
_MAX_SENDER_NAME_LENGTH = 100
_DEFAULT_SENDER_NAME = "CaddyBuddy"
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_FALSE_VALUES = frozenset({"false", "0", "no", "off"})
_FINGERPRINT_DOMAIN = b"smtp-delivery-v1\0"
_SMTP_LOG_SINK = LogSink(
    debug=logger.debug,
    info=logger.info,
    warning=logger.warning,
    error=logger.error,
)


class MailSettingsError(ValueError):
    """Raised with a message that is safe to show to the administrator."""


@dataclass(frozen=True, slots=True)
class SmtpSettings:
    """Delivery settings; the password is plaintext in memory and hidden from ``repr``."""

    host: str = ""
    port: int = 587
    security: str = "starttls"
    verify_certificate: bool = True
    username: str = ""
    password: str = field(default="", repr=False)
    sender_address: str = ""
    sender_name: str = _DEFAULT_SENDER_NAME

    @property
    def is_complete(self) -> bool:
        return bool(self.host and self.sender_address)


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    """Result of one send; ``uncertain`` means the server may still have accepted the mail."""

    ok: bool
    uncertain: bool = False
    message: str = ""
    detail: str = ""

    @property
    def sent(self) -> bool:
        return self.ok or self.uncertain


def _parse_port(value: object) -> int:
    try:
        port = int(str(value).strip())
    except ValueError:
        raise MailSettingsError(
            "The port must be a number between 1 and 65535."
        ) from None
    if not 1 <= port <= 65535:
        raise MailSettingsError("The port must be a number between 1 and 65535.")
    return port


def _validate_host(value: str) -> str:
    host = value.strip()
    if not host:
        raise MailSettingsError("Enter the SMTP host.")
    if len(host) > _MAX_HOST_LENGTH or _CONTROL_RE.search(host):
        raise MailSettingsError("The SMTP host is not valid.")
    if _HOST_RE.fullmatch(host):
        return host
    try:
        return ipaddress.ip_address(host).compressed
    except ValueError:
        raise MailSettingsError(
            "The SMTP host is not a valid host name or IP address."
        ) from None


def _validate_text(value: str, *, label: str, max_length: int) -> str:
    cleaned = value.strip()
    if len(cleaned) > max_length or _CONTROL_RE.search(cleaned):
        raise MailSettingsError(f"The {label} is not valid.")
    return cleaned


def settings_fingerprint(settings: SmtpSettings) -> str:
    """Keyed digest of everything that decides whether a mail is delivered; the sender name is excluded."""
    material = "\0".join(
        (
            settings.host,
            str(settings.port),
            settings.security,
            str(settings.verify_certificate),
            settings.username,
            settings.password,
            settings.sender_address,
        )
    )
    return hmac.digest(
        mail_pin_key(), _FINGERPRINT_DOMAIN + material.encode("utf-8"), sha256
    ).hex()


async def get_smtp_settings(session: DbSession) -> SmtpSettings:
    stored = await app_settings_repository.get_all(session)
    try:
        port = int(stored["smtp_port"])
    except ValueError:
        port = 587
    security = (
        stored["smtp_security"]
        if stored["smtp_security"] in SMTP_SECURITY_MODES
        else "starttls"
    )
    return SmtpSettings(
        host=stored["smtp_host"],
        port=port,
        security=security,
        verify_certificate=stored["smtp_verify_certificate"].strip().lower()
        not in _FALSE_VALUES,
        username=stored["smtp_username"],
        password=decrypt_stored_secret(stored["smtp_password"]) or "",
        sender_address=stored["smtp_sender_address"],
        sender_name=stored["smtp_sender_name"] or _DEFAULT_SENDER_NAME,
    )


def smtp_settings_view(settings: SmtpSettings) -> dict[str, object]:
    """Return the form values for a template; the password is never included."""
    return {
        "host": settings.host,
        "port": settings.port,
        "security": settings.security,
        "verify_certificate": settings.verify_certificate,
        "username": settings.username,
        "password_set": bool(settings.password),
        "sender_address": settings.sender_address,
        "sender_name": settings.sender_name,
    }


async def save_smtp_settings(
    session: DbSession,
    *,
    host: str,
    port: object,
    security: str,
    verify_certificate: bool,
    username: str,
    password: str,
    sender_address: str,
    sender_name: str,
) -> SmtpSettings:
    """Validate and store the settings; a blank password keeps the stored one. The caller commits."""
    if security not in SMTP_SECURITY_MODES:
        raise MailSettingsError("Choose STARTTLS or SSL/TLS.")
    clean_username = _validate_text(
        username, label="SMTP username", max_length=_MAX_FIELD_LENGTH
    )
    if len(password) > _MAX_FIELD_LENGTH or _CONTROL_RE.search(password):
        raise MailSettingsError("The SMTP password is not valid.")
    address = sender_address.strip()
    if len(address) > _MAX_FIELD_LENGTH or not validate_email(address):
        raise MailSettingsError("Enter a valid sender email address.")
    name = _validate_text(
        sender_name, label="sender name", max_length=_MAX_SENDER_NAME_LENGTH
    )
    current = await get_smtp_settings(session)
    if not clean_username:
        effective_password = ""
    else:
        effective_password = password or current.password
        if not effective_password:
            raise MailSettingsError("Enter the SMTP password for this username.")
    candidate = SmtpSettings(
        host=_validate_host(host),
        port=_parse_port(port),
        security=security,
        verify_certificate=verify_certificate,
        username=clean_username,
        password=effective_password,
        sender_address=address.lower(),
        sender_name=name or _DEFAULT_SENDER_NAME,
    )
    if await get_mail_pin_mode(session) is not MailPinMode.OFF and settings_fingerprint(
        candidate
    ) != settings_fingerprint(current):
        raise MailSettingsError(
            "Switch the email PIN mode to Off before changing the delivery settings."
        )
    values = {
        "smtp_host": candidate.host,
        "smtp_port": str(candidate.port),
        "smtp_security": candidate.security,
        "smtp_verify_certificate": "true" if candidate.verify_certificate else "false",
        "smtp_username": candidate.username,
        "smtp_password": encrypt_stored_secret(candidate.password)
        if candidate.password
        else "",
        "smtp_sender_address": candidate.sender_address,
        "smtp_sender_name": candidate.sender_name,
    }
    for key, value in values.items():
        await app_settings_repository.set(session, key, value)
    return candidate


def _clean_reply(text: str, secret: str) -> str:
    cleaned = _CONTROL_RE.sub(" ", text)
    if secret:
        cleaned = cleaned.replace(secret, "***")
    return cleaned.strip()[:_MAX_REPLY_LENGTH]


def _classify_failure(result: SendResult, password: str) -> DeliveryOutcome:
    error = str(result.error or "")
    lowered = error.lower()
    if result.uncertain:
        message = "The server may or may not have accepted the message."
    elif "auth" in lowered:
        message = "The SMTP server rejected the username or password."
    elif "certificate" in lowered or "ssl" in lowered or "tls" in lowered:
        message = "The TLS handshake or certificate check failed."
    elif "recipient" in lowered or result.report.refused_primary:
        message = "The server refused the recipient address."
    elif (
        "connect" in lowered
        or "refused" in lowered
        or "timed out" in lowered
        or "resolution" in lowered
    ):
        message = "Could not connect to the SMTP server."
    else:
        message = "The SMTP server did not accept the message."
    return DeliveryOutcome(
        ok=False,
        uncertain=result.uncertain,
        message=message,
        detail=_clean_reply(error, password),
    )


async def deliver_message(
    settings: SmtpSettings, rendered: RenderedMail, recipient: str
) -> DeliveryOutcome:
    """Send one message with a single attempt; every failure becomes an outcome, never an exception."""
    if not settings.is_complete:
        return DeliveryOutcome(ok=False, message="The SMTP settings are incomplete.")
    config = SmtpConfig(
        host=settings.host,
        port=settings.port,
        starttls=settings.security == "starttls",
        implicit_tls=settings.security == "ssl",
        validate_certificate=settings.verify_certificate,
        username=settings.username,
        password=settings.password,
        timeout=_SOCKET_TIMEOUT_SECONDS,
    )

    def build(recipients: list[str]):
        return build_mail_message(
            rendered,
            sender_name=settings.sender_name,
            sender_address=settings.sender_address,
            recipient=recipients[0] if recipients else recipient,
        )

    try:
        async with asyncio.timeout(_SEND_DEADLINE_SECONDS):
            result = await asyncio.to_thread(
                send_with_retry,
                config,
                build,
                settings.sender_address,
                recipient,
                max_retries=1,
                timeout=_SOCKET_TIMEOUT_SECONDS,
                log=_SMTP_LOG_SINK,
            )
    except TimeoutError:
        return DeliveryOutcome(
            ok=False, uncertain=True, message="The SMTP server did not answer in time."
        )
    except SmtpConfigError:
        return DeliveryOutcome(
            ok=False, message="The SMTP connection settings are not usable."
        )
    except OSError, ValueError:
        logger.warning(
            "Sending a mail failed before the SMTP exchange completed.", exc_info=True
        )
        return DeliveryOutcome(ok=False, message="The message could not be sent.")
    if result.ok:
        return DeliveryOutcome(ok=True, uncertain=result.uncertain)
    return _classify_failure(result, settings.password)


async def send_test_mail(session: DbSession, recipient: str) -> DeliveryOutcome:
    """Send the test message; only a success records the fingerprint that unlocks the modes. The caller commits."""
    settings = await get_smtp_settings(session)
    outcome = await deliver_message(settings, render_smtp_test(), recipient)
    if outcome.ok and not outcome.uncertain:
        await app_settings_repository.set(
            session, "smtp_test_fingerprint", settings_fingerprint(settings)
        )
    return outcome


async def is_delivery_tested(
    session: DbSession, settings: SmtpSettings | None = None
) -> bool:
    """True when a clean test mail was sent with exactly the current delivery settings."""
    current = settings or await get_smtp_settings(session)
    stored_fingerprint = await app_settings_repository.get(
        session, "smtp_test_fingerprint"
    )
    return current.is_complete and hmac.compare_digest(
        stored_fingerprint, settings_fingerprint(current)
    )


async def set_mail_pin_mode(session: DbSession, mode: MailPinMode) -> int:
    """Store the mode and return how many accounts lost their mail PIN. The caller commits."""
    current_mode = await get_mail_pin_mode(session)
    if mode is not MailPinMode.OFF and not await is_delivery_tested(session):
        raise MailSettingsError(
            "Send a successful test email with the current delivery settings first."
        )
    cleared = 0
    if (
        current_mode is MailPinMode.SECOND_FACTOR
        and mode is not MailPinMode.SECOND_FACTOR
    ):
        cleared = await user_repository.clear_mail_pin_for_all(session)
    await app_settings_repository.set(session, "mail_pin_mode", mode.value)
    return cleared


def mail_pin_card_state(mode: MailPinMode, user: object) -> str:
    """Name the one state of the account's email PIN card; an active method locks the other one."""
    if getattr(user, "mail_pin_enabled", False):
        return "enabled"
    if getattr(user, "otp_enabled", False):
        return "totp_active"
    if mode is not MailPinMode.SECOND_FACTOR:
        return "mode_unavailable"
    if not getattr(user, "email", None):
        return "needs_email"
    return "available"


async def get_mail_settings_page_state(
    session: DbSession, user: object
) -> dict[str, object]:
    """Everything the Email tab and the Security cards render; the SMTP password is never included."""
    mode = await get_mail_pin_mode(session)
    settings = await get_smtp_settings(session)
    email = getattr(user, "email", None)
    return {
        "mode": mode.value,
        "smtp": smtp_settings_view(settings),
        "smtp_tested": await is_delivery_tested(session, settings),
        "smtp_locked": mode is not MailPinMode.OFF,
        "account_email": mask_email(email) if email else None,
        "mail_pin_enabled": bool(getattr(user, "mail_pin_enabled", False)),
        "mail_pin_card": mail_pin_card_state(mode, user),
    }
