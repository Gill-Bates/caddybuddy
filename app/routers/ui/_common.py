#!/usr/bin/env python3
#
# app/routers/ui/_common.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import logging
from collections.abc import Sequence
from sqlite3 import Error as SqliteError

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import FormData

from app.database.session import DbSession
from app.dependencies.web import (
    get_session_user,
    push_flash,
    redirect_to,
    safe_redirect_path,
    validate_csrf_token,
)
from app.models.entities import User
from app.services.caddy_onboarding import get_onboarding_state

logger = logging.getLogger(__name__)

_MAX_FORM_BODY_BYTES = 2 * 1024 * 1024
_CHECKBOX_TRUE_VALUES = frozenset({"1", "true", "on", "yes"})


async def require_onboarding_completed(session: DbSession) -> Response | None:
    """Return a redirect to /onboarding when the wizard has not been completed, else None."""
    state = await get_onboarding_state(session)
    if state.status != "completed":
        return redirect_to("/onboarding")
    return None


async def require_user(request: Request, session: DbSession) -> User | None:
    """Return the current user, or None if not authenticated.

    UI routes use this instead of ``app.dependencies.web.require_api_user`` so an
    anonymous visitor gets a redirect or flash rather than a 401 body.
    """
    return await get_session_user(request, session)


async def require_admin(request: Request, session: DbSession) -> User | None:
    """Return the current user if admin, else None (with flash)."""
    current_user = await require_user(request, session)
    if current_user is None:
        return None
    if current_user.role != "admin":
        push_flash(request, "danger", "Administrator access is required.")
        return None
    return current_user


async def admin_or_denial(
    request: Request,
    session: DbSession,
    *,
    json_response: bool = False,
) -> User | Response:
    """Return the admin user, or the response that denies access.

    Anonymous visitors get 401 (JSON) or a redirect to /login; signed-in non-admins
    get 403 (JSON) or a redirect to / with a flash.
    """
    current_user = await require_user(request, session)
    if current_user is None:
        if json_response:
            return JSONResponse({"success": False, "message": "Authentication required."}, status_code=401)
        return redirect_to("/login")
    if current_user.role != "admin":
        if json_response:
            return JSONResponse({"success": False, "message": "Administrator access is required."}, status_code=403)
        push_flash(request, "danger", "Administrator access is required.")
        return redirect_to("/")
    return current_user


async def validated_csrf_form(request: Request) -> FormData:
    """Parse form data and validate CSRF token."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            parsed_length = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid form body length.") from exc
        if parsed_length < 0:
            raise HTTPException(status_code=400, detail="Invalid form body length.")
        if parsed_length > _MAX_FORM_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Form body too large.")
    form = await request.form()
    validate_csrf_token(request, str(form.get("csrf_token", "")))
    return form


def safe_next(next_path: str | None) -> str:
    """Sanitize the 'next' redirect path to prevent open redirects."""
    return safe_redirect_path(next_path, fallback="/")


def parse_int(value: object, *, default: int | None = None) -> int | None:
    """Parse an integer from a form value, returning default on failure."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_checkbox(value: object) -> bool:
    """Return True when a form value represents a checked checkbox.

    Browsers submit ``on`` for a checked box, but the same forms are also driven
    by fetch/JSON clients that send ``true``/``1``/``yes``; an unchecked box is
    omitted entirely and therefore arrives here as ``None``.
    """
    return str(value or "").strip().lower() in _CHECKBOX_TRUE_VALUES


async def commit_and_flash(
    session: DbSession,
    request: Request,
    *,
    flashes: Sequence[tuple[str, str]] = (),
) -> None:
    """Commit the current transaction and push flash messages."""
    try:
        await session.commit()
    except SqliteError:
        logger.exception("Failed to commit current transaction")
        if getattr(session, "is_active", False):
            try:
                await session.rollback()
            except SqliteError:
                logger.exception("Failed to roll back current transaction")
        raise
    for category, message in flashes:
        push_flash(request, category, message)
