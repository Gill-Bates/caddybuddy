#!/usr/bin/env python3
#
# app/routers/ui/pin_login.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from starlette.background import BackgroundTask

from app.config.limiter import rate_limit
from app.config.settings import get_settings
from app.database.session import DbSession, get_db_session
from app.dependencies.web import (
    PendingPinChallenge,
    get_session_user,
    initialize_pending_otp_session,
    initialize_pending_pin_session,
    pending_pin_challenge,
    push_flash,
    redirect_to,
    render_template,
    user_session_fingerprint,
)
from app.models.entities import User
from app.repositories.users import user_repository
from app.services.mail_pin import (
    MAX_IDENTIFIER_LENGTH,
    StartResult,
    check_code,
    send_login_code,
    start_second_factor,
    verify_login_code_for_identifier,
)
from app.services.runtime_settings import MailPinMode, get_mail_pin_mode
from app.utils.hidden_captcha import (
    HONEYPOT_FIELD_NAME,
    CaptchaOutcome,
    verify_captcha_token,
)
from app.utils.security_logging import log_authentication_failure

from ._common import logger, safe_next, validated_csrf_form
from .auth import _CAPTCHA_REJECTED_MESSAGE, _captcha_context, _complete_login

router = APIRouter()

_MAX_CODE_INPUT_LENGTH = 64
_RATE_LIMITS = [Depends(rate_limit("5/minute")), Depends(rate_limit("20/hour"))]
GENERIC_REQUEST_NOTICE = "If the details match an account that can receive email codes, a code has been sent."
_INVALID_CODE_MESSAGE = "Invalid or expired code."
_DELIVERY_FAILED_MESSAGE = "We could not send the sign-in code. Try again later."
_RATE_LIMITED_MESSAGE = "Too many codes were requested. Try again in a few minutes."


def _render_pin_page(
    request: Request,
    *,
    stage: str,
    next_path: str,
    status_code: int = 200,
    error_message: str | None = None,
    kind: str | None = None,
) -> HTMLResponse:
    context: dict[str, object] = {
        "pin_stage": stage,
        "pin_kind": kind,
        "safe_next_url": safe_next(next_path),
        "pin_error_message": error_message,
        "pin_request_notice": GENERIC_REQUEST_NOTICE,
    }
    if stage == "request":
        context.update(_captcha_context())
    return render_template(
        request,
        "pin_login.html",
        current_user=None,
        context=context,
        status_code=status_code,
    )


async def _second_factor_user(
    session: DbSession, pending: PendingPinChallenge
) -> User | None:
    """Return the account of a mode (a) challenge while it still matches the session fingerprint."""
    if pending.user_id is None or pending.fingerprint is None:
        return None
    user = await user_repository.get_by_id(session, pending.user_id)
    if user is None or not user.is_active:
        return None
    if not hmac.compare_digest(pending.fingerprint, user_session_fingerprint(user)):
        return None
    return user


@router.get("/login/pin", response_class=HTMLResponse)
async def pin_login_page(
    request: Request, session: DbSession = Depends(get_db_session)
) -> Response:
    if await get_session_user(request, session) is not None:
        return redirect_to("/")
    pending = pending_pin_challenge(request)
    if pending is not None:
        return _render_pin_page(
            request, stage="verify", next_path=pending.next_path, kind=pending.kind
        )
    if await get_mail_pin_mode(session) is not MailPinMode.LOGIN:
        return redirect_to("/login")
    next_path = safe_next(str(request.query_params.get("next", "/")) or "/")
    return _render_pin_page(request, stage="request", next_path=next_path)


@router.post("/login/pin/request", dependencies=_RATE_LIMITS)
async def pin_login_request(
    request: Request, session: DbSession = Depends(get_db_session)
) -> Response:
    form = await validated_csrf_form(request)
    if await get_mail_pin_mode(session) is not MailPinMode.LOGIN:
        return redirect_to("/login")
    next_path = safe_next(str(form.get("next", "/")) or "/")
    outcome = verify_captcha_token(
        token=str(form.get("captcha_token", "")),
        honeypot=str(form.get(HONEYPOT_FIELD_NAME, "")),
        secret_key=get_settings().secret_key.get_secret_value(),
    )
    if outcome is not CaptchaOutcome.OK:
        log_authentication_failure(
            request, username=None, reason="anti_bot_rejected", status_code=403
        )
        return _render_pin_page(
            request,
            stage="request",
            next_path=next_path,
            status_code=403,
            error_message=_CAPTCHA_REJECTED_MESSAGE,
        )
    identifier = str(form.get("identifier", "")).strip()[:MAX_IDENTIFIER_LENGTH]
    initialize_pending_pin_session(
        request, kind="login", next_path=next_path, identifier=identifier
    )
    response = redirect_to("/login/pin")
    response.background = BackgroundTask(send_login_code, identifier)
    return response


@router.post("/login/pin", dependencies=_RATE_LIMITS)
async def pin_login_action(
    request: Request, session: DbSession = Depends(get_db_session)
) -> Response:
    pending = pending_pin_challenge(request)
    if pending is None:
        return redirect_to("/login")
    form = await validated_csrf_form(request)
    code = str(form.get("code", "")).strip()
    if len(code) > _MAX_CODE_INPUT_LENGTH:
        code = ""
    if pending.kind == "second_factor":
        user = await _second_factor_user(session, pending)
        if user is None:
            request.session.clear()
            return redirect_to("/login")
        verified = await check_code(session, user, "login", code)
        logged_name = user.username
    else:
        identifier = pending.identifier or ""
        user = await verify_login_code_for_identifier(session, identifier, code)
        verified = user is not None
        logged_name = identifier
    if not verified or user is None:
        log_authentication_failure(
            request, username=logged_name, reason="invalid_mail_pin", status_code=403
        )
        return _render_pin_page(
            request,
            stage="verify",
            next_path=pending.next_path,
            status_code=403,
            error_message=_INVALID_CODE_MESSAGE,
            kind=pending.kind,
        )
    if pending.kind == "login" and user.otp_enabled:
        initialize_pending_otp_session(request, user, next_path=pending.next_path)
        return redirect_to("/login/otp")
    await _complete_login(request, session, user)
    logger.info("Mail PIN login completed for username=%r", user.username)
    return redirect_to(pending.next_path)


@router.post("/login/pin/resend", dependencies=_RATE_LIMITS)
async def pin_login_resend(
    request: Request, session: DbSession = Depends(get_db_session)
) -> Response:
    pending = pending_pin_challenge(request)
    if pending is None:
        return redirect_to("/login")
    await validated_csrf_form(request)
    if pending.kind == "login":
        response = redirect_to("/login/pin")
        response.background = BackgroundTask(send_login_code, pending.identifier or "")
        return response
    user = await _second_factor_user(session, pending)
    if user is None:
        request.session.clear()
        return redirect_to("/login")
    result = await start_second_factor(session, user)
    if result is StartResult.DELIVERY_FAILED:
        return _render_pin_page(
            request,
            stage="verify",
            next_path=pending.next_path,
            status_code=503,
            error_message=_DELIVERY_FAILED_MESSAGE,
            kind=pending.kind,
        )
    if result is StartResult.RATE_LIMITED:
        push_flash(request, "danger", _RATE_LIMITED_MESSAGE)
    else:
        push_flash(request, "success", "A new code has been sent.")
    return redirect_to("/login/pin")
