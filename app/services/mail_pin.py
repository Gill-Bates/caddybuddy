#!/usr/bin/env python3
#
# app/services/mail_pin.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Issue, mail and verify the six-digit sign-in and enrollment codes."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from gillbates_auth_toolkit import (
    DEFAULT_MAX_FAILED_ATTEMPTS,
    DEFAULT_MAX_REQUESTS_PER_WINDOW,
    DEFAULT_REQUEST_WINDOW,
    IssuedLoginCode,
    hash_login_code,
    issue_login_code,
    verify_login_code,
)

from app.database.session import DbSession, get_session_factory
from app.models.base import utc_now
from app.models.entities import User
from app.repositories.mail_pin import mail_pin_repository
from app.repositories.users import user_repository
from app.services.auth import SecondFactorConflictError, mail_pin_key
from app.services.mail_settings import (
    DeliveryOutcome,
    SmtpSettings,
    deliver_message,
    get_smtp_settings,
)
from app.services.runtime_settings import MailPinMode, get_mail_pin_mode
from app.utils.mail_templates import RenderedMail, render_mail_pin

logger = logging.getLogger(__name__)

CODE_LENGTH = 6
CODE_LIFETIME_MINUTES = 10
MAX_FAILED_ATTEMPTS = DEFAULT_MAX_FAILED_ATTEMPTS
MAX_REQUESTS_PER_WINDOW = DEFAULT_MAX_REQUESTS_PER_WINDOW
REQUEST_WINDOW: timedelta = DEFAULT_REQUEST_WINDOW
MAX_IDENTIFIER_LENGTH = 255
_DUMMY_SUBJECT = "0:dummy"
_NO_ACCOUNT_ID = 0


class StartResult(StrEnum):
    SENT = "sent"
    RATE_LIMITED = "rate_limited"
    DELIVERY_FAILED = "delivery_failed"


class MailPinUnavailableError(ValueError):
    """Raised with a message that is safe to show when mail PIN cannot be used for this request."""


@dataclass(frozen=True, slots=True)
class PreparedMail:
    """A rendered code mail whose delivery was deferred until after the HTTP response."""

    settings: SmtpSettings
    rendered: RenderedMail
    recipient: str

    def __repr__(self) -> str:
        return "PreparedMail(<redacted>)"


def _subject(user_id: int | None, purpose: str) -> str:
    return f"{user_id}:{purpose}"


def _issue(user_id: int | None, purpose: str, now: datetime | None) -> IssuedLoginCode:
    return issue_login_code(
        mail_pin_key(),
        _subject(user_id, purpose),
        ttl_minutes=CODE_LIFETIME_MINUTES,
        length=CODE_LENGTH,
        now=now,
    )


async def request_code(
    session: DbSession,
    user: User,
    purpose: str,
    *,
    now: datetime | None = None,
) -> IssuedLoginCode | None:
    """Replace the account's code and return it, or None when the request limit is reached."""
    issued = _issue(user.id, purpose, now)
    stored = await mail_pin_repository.issue(
        session,
        user_id=user.id,
        purpose=purpose,
        code_digest=issued.digest,
        expires_at=issued.expires_at,
        now=issued.issued_at,
        max_requests=MAX_REQUESTS_PER_WINDOW,
        window=REQUEST_WINDOW,
    )
    # Commit before any mail is sent so no write lock is held during the SMTP exchange.
    await session.commit()
    return issued if stored else None


def dummy_check(submitted: object) -> None:
    """Do the work of a failed verification so unknown and known accounts cost the same."""
    key = mail_pin_key()
    verify_login_code(
        key,
        _DUMMY_SUBJECT,
        submitted,
        hash_login_code(key, _DUMMY_SUBJECT, "0" * CODE_LENGTH, length=CODE_LENGTH),
        length=CODE_LENGTH,
    )


async def check_code(
    session: DbSession,
    user: User,
    purpose: str,
    submitted: object,
    *,
    now: datetime | None = None,
) -> bool:
    """Count the guess, compare in constant time and redeem the code once."""
    moment = now or utc_now()
    digest = await mail_pin_repository.register_attempt(
        session,
        user_id=user.id,
        purpose=purpose,
        now=moment,
        max_attempts=MAX_FAILED_ATTEMPTS,
    )
    # The guess must be stored even when the caller ends the request without a commit.
    await session.commit()
    if digest is None:
        dummy_check(submitted)
        return False
    if not verify_login_code(
        mail_pin_key(),
        _subject(user.id, purpose),
        submitted,
        digest,
        length=CODE_LENGTH,
    ):
        return False
    redeemed = await mail_pin_repository.redeem(
        session,
        user_id=user.id,
        purpose=purpose,
        code_digest=digest,
        now=moment,
        max_attempts=MAX_FAILED_ATTEMPTS,
    )
    await session.commit()
    return redeemed


async def _prepare(
    session: DbSession, user: User, issued: IssuedLoginCode, purpose: str
) -> PreparedMail | None:
    if not user.email:
        return None
    return PreparedMail(
        settings=await get_smtp_settings(session),
        rendered=render_mail_pin(
            purpose=purpose,
            username=user.username,
            code=issued.code,
            expires_minutes=CODE_LIFETIME_MINUTES,
        ),
        recipient=user.email,
    )


async def deliver_prepared(prepared: PreparedMail) -> DeliveryOutcome:
    outcome = await deliver_message(
        prepared.settings, prepared.rendered, prepared.recipient
    )
    if not outcome.sent:
        logger.warning("Mail PIN delivery failed: %s", outcome.message)
    return outcome


async def _issue_and_send(session: DbSession, user: User, purpose: str) -> StartResult:
    issued = await request_code(session, user, purpose)
    if issued is None:
        return StartResult.RATE_LIMITED
    prepared = await _prepare(session, user, issued, purpose)
    if prepared is None or not (await deliver_prepared(prepared)).sent:
        await mail_pin_repository.delete(session, user.id)
        await session.commit()
        return StartResult.DELIVERY_FAILED
    return StartResult.SENT


async def start_second_factor(session: DbSession, user: User) -> StartResult:
    """Mail the sign-in code to an account that passed the password step."""
    return await _issue_and_send(session, user, "login")


async def _require_enrollment_allowed(session: DbSession, user: User) -> None:
    if user.otp_enabled:
        raise SecondFactorConflictError(
            "Turn off the authenticator app before setting up email PIN."
        )
    if user.mail_pin_enabled:
        raise MailPinUnavailableError(
            "Email PIN is already turned on for this account."
        )
    if await get_mail_pin_mode(session) is not MailPinMode.SECOND_FACTOR:
        raise MailPinUnavailableError(
            "Email PIN is not available as a second factor right now."
        )
    if not user.email:
        raise MailPinUnavailableError("Set an account email address first.")


async def begin_enrollment(session: DbSession, user: User) -> StartResult:
    """Mail a confirmation code to the account address."""
    await _require_enrollment_allowed(session, user)
    return await _issue_and_send(session, user, "enroll")


async def confirm_enrollment(session: DbSession, user: User, submitted: object) -> bool:
    """Turn email PIN on after the mailbox proved itself; the caller commits nothing further."""
    await _require_enrollment_allowed(session, user)
    if not await check_code(session, user, "enroll", submitted):
        return False
    if not await user_repository.enable_mail_pin(session, user):
        raise SecondFactorConflictError(
            "Turn off the authenticator app before setting up email PIN."
        )
    await session.commit()
    return True


async def _find_login_account(session: DbSession, identifier: str) -> User | None:
    """Look up by email when the text contains ``@``, else by username; malformed input is not found."""
    cleaned = identifier.strip()
    if not cleaned or len(cleaned) > MAX_IDENTIFIER_LENGTH:
        return None
    try:
        if "@" in cleaned:
            return await user_repository.get_by_email(session, cleaned)
        return await user_repository.get_by_username(session, cleaned)
    except ValueError:
        return None


async def prepare_login_code(
    session: DbSession, identifier: str
) -> PreparedMail | None:
    """Passwordless request: issue a code when the account qualifies, else do the same work and return None."""
    user = await _find_login_account(session, identifier)
    if (
        user is None
        or not user.is_active
        or not user.email
        or await get_mail_pin_mode(session) is not MailPinMode.LOGIN
    ):
        _issue(None, "login", None)
        return None
    issued = await request_code(session, user, "login")
    if issued is None:
        return None
    return await _prepare(session, user, issued, "login")


async def send_login_code(identifier: str) -> None:
    """Issue and mail a passwordless code after the response, so the request never reveals the account."""
    async with get_session_factory()() as session:
        prepared = await prepare_login_code(session, identifier)
    if prepared is not None:
        await deliver_prepared(prepared)


async def verify_login_code_for_identifier(
    session: DbSession, identifier: str, submitted: object
) -> User | None:
    """Passwordless verification; every failure returns None and costs the same work."""
    user = await _find_login_account(session, identifier)
    mode = await get_mail_pin_mode(session)
    if user is None or not user.is_active or mode is not MailPinMode.LOGIN:
        await mail_pin_repository.register_attempt(
            session,
            user_id=_NO_ACCOUNT_ID,
            purpose="login",
            now=utc_now(),
            max_attempts=MAX_FAILED_ATTEMPTS,
        )
        await session.commit()
        dummy_check(submitted)
        return None
    return user if await check_code(session, user, "login", submitted) else None
