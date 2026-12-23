#!/usr/bin/env python3
#
# app/routers/ui/mail_settings.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from app.config.limiter import rate_limit
from app.database.session import DbSession, get_db_session
from app.dependencies.web import (
    initialize_user_session,
    push_flash,
    redirect_to,
    render_template,
)
from app.models.entities import User
from app.repositories.users import DuplicateUserError, user_repository
from app.services.auth import SecondFactorConflictError, auth_service
from app.services.mail_pin import (
    MailPinUnavailableError,
    StartResult,
    begin_enrollment,
    confirm_enrollment,
)
from app.services.mail_settings import (
    MailSettingsError,
    save_smtp_settings,
    send_test_mail,
    set_mail_pin_mode,
)
from app.services.runtime_settings import MailPinMode, get_mail_pin_mode
from app.utils.ssllabs import mask_email

from ._common import admin_or_denial, parse_checkbox, validated_csrf_form
from .settings import _expects_json_response

logger = logging.getLogger(__name__)
router = APIRouter()

_EMAIL_PANEL = "settingsMailPanel"
_SECURITY_PANEL = "settingsSecurityPanel"
_MAX_CODE_INPUT_LENGTH = 64
_PASSWORD_INCORRECT = "Current password is incorrect."


def _mail_response(
    request: Request,
    *,
    success: bool,
    message: str,
    status_code: int = 200,
    panel: str = _SECURITY_PANEL,
) -> Response:
    """Answer with JSON for fetch clients, else flash and return to the tab that owns the form."""
    if _expects_json_response(request):
        return JSONResponse(
            {"success": success, "message": message}, status_code=status_code
        )
    push_flash(request, "success" if success else "danger", message)
    return redirect_to(f"/settings#{panel}")


async def _verified_form(request: Request, user: User):
    """Parse the CSRF-checked form and return it, or a refusal response when the password is wrong."""
    form = await validated_csrf_form(request)
    if not await auth_service.verify_password(
        str(form.get("current_password", "")), user.password_hash
    ):
        return _mail_response(
            request, success=False, message=_PASSWORD_INCORRECT, status_code=400
        )
    return form


def _setup_page(
    request: Request,
    user: User,
    *,
    error_message: str | None = None,
    status_code: int = 200,
) -> Response:
    response = render_template(
        request,
        "mail_pin_setup.html",
        current_user=user,
        context={
            "mail_pin_masked_email": mask_email(user.email),
            "mail_pin_error_message": error_message,
        },
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post(
    "/settings/mail",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit("10/minute"))],
)
async def save_mail_settings(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(
        request, session, json_response=_expects_json_response(request)
    )
    if isinstance(current_user, Response):
        return current_user
    form = await validated_csrf_form(request)
    try:
        await save_smtp_settings(
            session,
            host=str(form.get("smtp_host", "")),
            port=form.get("smtp_port", ""),
            security=str(form.get("smtp_security", "")),
            verify_certificate=parse_checkbox(form.get("smtp_verify_certificate")),
            username=str(form.get("smtp_username", "")),
            password=str(form.get("smtp_password", "")),
            sender_address=str(form.get("smtp_sender_address", "")),
            sender_name=str(form.get("smtp_sender_name", "")),
        )
    except MailSettingsError as exc:
        await session.rollback()
        return _mail_response(
            request,
            success=False,
            message=str(exc),
            status_code=400,
            panel=_EMAIL_PANEL,
        )
    await session.commit()
    return _mail_response(
        request,
        success=True,
        message="Email delivery settings saved. Send a test email to confirm that they work.",
        panel=_EMAIL_PANEL,
    )


@router.post(
    "/settings/mail/test",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit("3/minute"))],
)
async def send_test_email(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(
        request, session, json_response=_expects_json_response(request)
    )
    if isinstance(current_user, Response):
        return current_user
    await validated_csrf_form(request)
    if not current_user.email:
        return _mail_response(
            request,
            success=False,
            message="Set your account email address on the Security tab first. The test email is sent there.",
            status_code=400,
            panel=_EMAIL_PANEL,
        )
    outcome = await send_test_mail(session, current_user.email)
    await session.commit()
    if outcome.ok and not outcome.uncertain:
        return _mail_response(
            request,
            success=True,
            message=f"Test email sent to {mask_email(current_user.email)}.",
            panel=_EMAIL_PANEL,
        )
    message = f"{outcome.message} {outcome.detail}".strip()
    return _mail_response(
        request, success=False, message=message, status_code=502, panel=_EMAIL_PANEL
    )


@router.post(
    "/settings/mail/mode",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit("10/minute"))],
)
async def update_mail_pin_mode(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(
        request, session, json_response=_expects_json_response(request)
    )
    if isinstance(current_user, Response):
        return current_user
    form = await validated_csrf_form(request)
    try:
        mode = MailPinMode(str(form.get("mode", "")))
    except ValueError:
        return _mail_response(
            request,
            success=False,
            message="Choose one of the listed modes.",
            status_code=400,
            panel=_EMAIL_PANEL,
        )
    try:
        cleared = await set_mail_pin_mode(session, mode)
    except MailSettingsError as exc:
        await session.rollback()
        return _mail_response(
            request,
            success=False,
            message=str(exc),
            status_code=400,
            panel=_EMAIL_PANEL,
        )
    await session.commit()
    if cleared:
        refreshed = await user_repository.get_by_id(session, current_user.id)
        if refreshed is not None:
            initialize_user_session(request, refreshed)
    message = {
        MailPinMode.OFF: "Email PIN is turned off.",
        MailPinMode.SECOND_FACTOR: "Email PIN after password is turned on.",
        MailPinMode.LOGIN: "Email PIN sign-in is turned on.",
    }[mode]
    if cleared:
        message = f"{message} {cleared} account(s) lost their email PIN setup."
    return _mail_response(request, success=True, message=message, panel=_EMAIL_PANEL)


@router.post(
    "/settings/mail-pin/enable",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit("5/minute"))],
)
async def begin_mail_pin_setup(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(
        request, session, json_response=_expects_json_response(request)
    )
    if isinstance(current_user, Response):
        return current_user
    form = await _verified_form(request, current_user)
    if isinstance(form, Response):
        return form
    try:
        result = await begin_enrollment(session, current_user)
    except SecondFactorConflictError as exc:
        return _mail_response(request, success=False, message=str(exc), status_code=409)
    except MailPinUnavailableError as exc:
        return _mail_response(request, success=False, message=str(exc), status_code=400)
    if result is StartResult.RATE_LIMITED:
        return _mail_response(
            request,
            success=False,
            message="Too many codes were requested. Try again in a few minutes.",
            status_code=429,
        )
    if result is StartResult.DELIVERY_FAILED:
        return _mail_response(
            request,
            success=False,
            message="We could not send the code. Check the delivery settings on the Email tab.",
            status_code=502,
        )
    return redirect_to("/settings/mail-pin")


@router.get("/settings/mail-pin", response_class=HTMLResponse)
async def mail_pin_setup_page(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(request, session)
    if isinstance(current_user, Response):
        return current_user
    if (
        current_user.mail_pin_enabled
        or current_user.otp_enabled
        or not current_user.email
        or await get_mail_pin_mode(session) is not MailPinMode.SECOND_FACTOR
    ):
        return redirect_to(f"/settings#{_SECURITY_PANEL}")
    return _setup_page(request, current_user)


@router.post(
    "/settings/mail-pin/confirm",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit("5/minute"))],
)
async def confirm_mail_pin_setup(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(
        request, session, json_response=_expects_json_response(request)
    )
    if isinstance(current_user, Response):
        return current_user
    form = await validated_csrf_form(request)
    code = str(form.get("code", ""))[:_MAX_CODE_INPUT_LENGTH]
    try:
        confirmed = await confirm_enrollment(session, current_user, code)
    except SecondFactorConflictError as exc:
        return _mail_response(request, success=False, message=str(exc), status_code=409)
    except MailPinUnavailableError as exc:
        return _mail_response(request, success=False, message=str(exc), status_code=400)
    if not confirmed:
        return _setup_page(
            request,
            current_user,
            error_message="Invalid or expired code. Start again from the Security tab to get a new code.",
            status_code=403,
        )
    initialize_user_session(request, current_user)
    return _mail_response(
        request, success=True, message="Email PIN is turned on for your account."
    )


@router.post(
    "/settings/mail-pin/disable",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit("5/minute"))],
)
async def disable_mail_pin(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(
        request, session, json_response=_expects_json_response(request)
    )
    if isinstance(current_user, Response):
        return current_user
    form = await _verified_form(request, current_user)
    if isinstance(form, Response):
        return form
    if not await user_repository.disable_mail_pin(session, current_user):
        await session.rollback()
        return _mail_response(
            request,
            success=False,
            message="Could not turn off email PIN.",
            status_code=400,
        )
    await session.commit()
    initialize_user_session(request, current_user)
    return _mail_response(
        request, success=True, message="Email PIN is turned off for your account."
    )


@router.post(
    "/settings/account-email",
    response_class=HTMLResponse,
    dependencies=[Depends(rate_limit("5/minute"))],
)
async def update_account_email(
    request: Request,
    session: DbSession = Depends(get_db_session),
):
    current_user = await admin_or_denial(
        request, session, json_response=_expects_json_response(request)
    )
    if isinstance(current_user, Response):
        return current_user
    form = await _verified_form(request, current_user)
    if isinstance(form, Response):
        return form
    try:
        await user_repository.set_email(
            session, current_user, str(form.get("email", ""))
        )
    except DuplicateUserError:
        await session.rollback()
        return _mail_response(
            request,
            success=False,
            message="This email address belongs to another account.",
            status_code=409,
        )
    except ValueError:
        await session.rollback()
        return _mail_response(
            request,
            success=False,
            message="Enter a valid email address.",
            status_code=400,
        )
    await session.commit()
    initialize_user_session(request, current_user)
    return _mail_response(
        request,
        success=True,
        message="Account email saved. Email PIN has to be set up again.",
    )
