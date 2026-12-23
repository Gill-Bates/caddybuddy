#!/usr/bin/env python3
#
# app/dependencies/web.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

import hmac
import math
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from hashlib import sha256
from urllib.parse import unquote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.routing import NoMatchFound

from app.config.settings import get_settings
from app.database.session import DbSession, get_db_session
from app.models.entities import User
from app.repositories.users import user_repository
from app.services.build_info import get_build_info

_MAX_CSRF_TOKEN_LENGTH = 256
_MAX_FLASHES = 5
_MAX_FLASH_MESSAGE_LENGTH = 500
_UNSAFE_REDIRECT_PATH_RE = re.compile(r"[\x00-\x1f\x7f\\]")
# Allow up to a minute of clock skew before treating a session timestamp as
# being from the future (and therefore tampered/invalid).
_SESSION_CLOCK_SKEW_SECONDS = 60
PIN_CHALLENGE_TTL_SECONDS = 600


settings = get_settings()
templates = Jinja2Templates(directory=settings.base_dir / "app" / "templates")


def _format_datetime(value: datetime | None) -> str:
    """Format a datetime in local time and return '-' for missing values."""
    if value is None:
        return "-"
    aware = _coerce_aware_datetime(value)
    return aware.astimezone().strftime("%Y-%m-%d %H:%M")


def _coerce_aware_datetime(value: datetime) -> datetime:
    """Treat naive datetimes as UTC before local rendering/comparison."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _days_until(value: datetime | None) -> int | None:
    """Return calendar days until ``value`` in local time, or ``None`` if missing."""
    if value is None:
        return None
    now = datetime.now(UTC).astimezone()
    return (_coerce_aware_datetime(value).astimezone().date() - now.date()).days


def _expiry_badge_class(value: datetime | None) -> str:
    """Return the Bootstrap badge class for an expiration timestamp."""
    days_until = _days_until(value)
    if days_until is None:
        return "text-bg-secondary"
    if days_until <= 0:
        return "text-bg-danger"
    if days_until <= 3:
        return "text-bg-warning"
    return "text-bg-success"


templates.env.filters["datetimeformat"] = _format_datetime
templates.env.filters["daysuntil"] = _days_until
templates.env.filters["expirybadgeclass"] = _expiry_badge_class


@cache
def _csrf_secret() -> bytes:
    """Return a cached CSRF subkey derived from the application secret."""
    master_secret = settings.secret_key.get_secret_value().encode("utf-8")
    return hmac.new(master_secret, b"csrf-v1", sha256).digest()


def _csrf_hmac(token: str) -> str:
    """Return the hex HMAC-SHA256 of a CSRF token under the CSRF subkey."""
    return hmac.new(_csrf_secret(), token.encode("utf-8"), sha256).hexdigest()


def _session_timestamp(value: object) -> float | None:
    """Return a positive float timestamp, or None when missing/invalid."""
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0:
        return None
    return parsed


def user_session_fingerprint(user: User) -> str:
    """Derive a short HMAC fingerprint from a user's authentication state.

    This binds each browser session to a specific database record.  After a DB
    reset the admin is recreated with a fresh bcrypt salt, so the fingerprint
    changes and any old session cookies are automatically rejected.
    """
    master_secret = settings.secret_key.get_secret_value().encode("utf-8")
    parts = [user.password_hash, user.otp_secret or "", str(bool(user.otp_enabled))]
    if user.mail_pin_enabled:
        # Appended only when set, so sessions that predate mail PIN stay valid.
        parts.append("mail-pin")
    authentication_state = "\0".join(parts)
    digest = hmac.new(master_secret, authentication_state.encode("utf-8"), sha256).hexdigest()
    return digest[:16]


async def get_session_user(request: Request, session: DbSession) -> User | None:
    """
    Return the authenticated user from session, or None if missing or expired.

    Session expiration rules:
    - Inactivity timeout: Session expires after the configured inactivity
      window (60 minutes by default) with no activity.
    - Absolute timeout: Session expires after the configured absolute window
      (24 hours by default), regardless of activity.
    - Each request extends the configured inactivity window.
    - Fingerprint mismatch: Session is rejected when the user's password or
      OTP authentication state changes (for example, after a database reset,
      password change, or two-factor change).

    Note: timeouts are enforced from timestamps stored inside the signed cookie.
    There is no server-side session store, so a captured cookie is replayable
    within its embedded absolute-timeout window. Revocation is possible via a
    password or OTP-state change (fingerprint rotation), account deactivation
    or deletion, or application-secret rotation.
    """
    user_id = request.session.get("user_id")
    if not user_id:
        return None

    now = time.time()
    created_at = _session_timestamp(request.session.get("session_created_at"))
    last_activity = _session_timestamp(request.session.get("session_last_activity"))

    # A session missing either timestamp predates the timeout fields and must not
    # be trusted, otherwise the absolute timeout would never be enforced.
    if created_at is None or last_activity is None:
        request.session.clear()
        return None

    # Reject timestamps from the future (clock tampering / corrupted cookie).
    if (
        created_at > now + _SESSION_CLOCK_SKEW_SECONDS
        or last_activity > now + _SESSION_CLOCK_SKEW_SECONDS
    ):
        request.session.clear()
        return None

    if (now - created_at) > settings.session_absolute_timeout_seconds:
        request.session.clear()
        return None

    if (now - last_activity) > settings.session_inactivity_timeout_seconds:
        request.session.clear()
        return None

    try:
        parsed_user_id = int(user_id)
    except (TypeError, ValueError):
        request.session.clear()
        return None

    user = await user_repository.get_by_id(session, parsed_user_id)
    if user is None or not user.is_active:
        request.session.clear()
        return None

    # Reject sessions whose fingerprint no longer matches the authentication state.
    # This catches DB resets, password changes, and OTP enrollment changes.
    stored_fingerprint = request.session.get("user_fingerprint")
    expected_fingerprint = user_session_fingerprint(user)
    if not isinstance(stored_fingerprint, str) or not hmac.compare_digest(
        stored_fingerprint, expected_fingerprint
    ):
        request.session.clear()
        return None

    request.session["session_last_activity"] = now
    return user


async def require_api_user(
    request: Request,
    session: DbSession = Depends(get_db_session),
) -> User:
    """Resolve the session user for JSON API routes, raising 401 when anonymous.

    UI routes use ``app.routers.ui._common.require_user`` instead, which returns
    ``None`` so the page can render a flash/redirect rather than an error body.
    """
    current_user = await get_session_user(request, session)
    if current_user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return current_user


async def require_admin_api_user(
    request: Request,
    session: DbSession = Depends(get_db_session),
) -> User:
    """Resolve the session user for admin-only JSON API routes.

    Raises 401 when anonymous and 403 when the user is not an administrator.
    """
    current_user = await require_api_user(request, session)
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator access is required.")
    return current_user


def ensure_csrf_token(request: Request) -> str:
    """Return the session-bound CSRF token in signed form for form rendering."""
    token = request.session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return f"{token}.{_csrf_hmac(token)}"


def ensure_csp_nonce(request: Request) -> str:
    """Return the per-request CSP nonce used for inline style and script authorization."""
    nonce = getattr(request.state, "csp_nonce", None)
    if not nonce:
        nonce = secrets.token_urlsafe(16)
        request.state.csp_nonce = nonce
    return nonce


def validate_csrf_token(request: Request, submitted_token: str | None) -> None:
    """Verify a submitted CSRF token against the session-bound signed value."""
    session_token = request.session.get("csrf_token")
    if (
        not session_token
        or not submitted_token
        or len(submitted_token) > _MAX_CSRF_TOKEN_LENGTH
    ):
        raise HTTPException(status_code=403, detail="Invalid CSRF token.")

    expected_token = f"{session_token}.{_csrf_hmac(session_token)}"
    if not hmac.compare_digest(submitted_token, expected_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token.")


def push_flash(request: Request, category: str, message: str) -> None:
    """Append a flash message to the current session, bounded in size and count."""
    flashes = list(request.session.get("flashes", []))
    flashes.append({
        "category": str(category)[:32],
        "message": str(message)[:_MAX_FLASH_MESSAGE_LENGTH],
    })
    request.session["flashes"] = flashes[-_MAX_FLASHES:]


def pop_flashes(request: Request) -> list[dict[str, str]]:
    """Return and clear flash messages from the current session."""
    return list(request.session.pop("flashes", []))


def safe_redirect_path(path: str | None, *, fallback: str = "/") -> str:
    """Return ``path`` only if it is a safe same-origin path, else ``fallback``.

    Rejects absolute URLs, protocol-relative paths, backslash tricks and control
    characters so the helper cannot be turned into an open redirect.
    """
    if not path or not path.startswith("/") or path.startswith(("//", "/\\")):
        return fallback
    decoded = unquote(path)
    if (
        not decoded.startswith("/")
        or decoded.startswith(("//", "/\\"))
        or _UNSAFE_REDIRECT_PATH_RE.search(path)
        or _UNSAFE_REDIRECT_PATH_RE.search(decoded)
    ):
        return fallback
    return path


def redirect_to(path: str, *, fallback: str = "/") -> RedirectResponse:
    """Return a 303 redirect response for a validated same-origin path."""
    return RedirectResponse(url=safe_redirect_path(path, fallback=fallback), status_code=303)


def optional_url_path_for(request: Request, route_name: str, **path_params: object) -> str | None:
    """Return a route path when present, else None for partial test apps."""
    try:
        return str(request.app.url_path_for(route_name, **path_params))
    except NoMatchFound:
        return None


def initialize_pending_otp_session(request: Request, user: User, *, next_path: str) -> None:
    """Replace the session with a pending, fingerprinted second-factor challenge.

    No authenticated session exists until the second factor is verified. Callers
    must pass an already-validated ``next_path``.
    """
    request.session.clear()
    request.session.update({
        "otp_pending_user_id": user.id,
        "otp_pending_created_at": time.time(),
        "otp_pending_next": next_path,
        "otp_pending_fingerprint": user_session_fingerprint(user),
    })


@dataclass(frozen=True, slots=True)
class PendingPinChallenge:
    kind: str
    next_path: str
    user_id: int | None = None
    fingerprint: str | None = None
    identifier: str | None = None


def initialize_pending_pin_session(
    request: Request,
    *,
    kind: str,
    next_path: str,
    user: User | None = None,
    identifier: str | None = None,
) -> None:
    """Replace the session with a pending mail PIN challenge.
    The cookie is readable by the client. The passwordless kind therefore stores
    only the typed identifier, never an account id, so it looks the same for
    existing and unknown accounts. Callers must pass a validated ``next_path``.
    """
    request.session.clear()
    state: dict[str, object] = {
        "pin_pending_kind": kind,
        "pin_pending_created_at": time.time(),
        "pin_pending_next": next_path,
    }
    if user is not None:
        state["pin_pending_user_id"] = user.id
        state["pin_pending_fingerprint"] = user_session_fingerprint(user)
    if identifier is not None:
        state["pin_pending_identifier"] = identifier
    request.session.update(state)


def pending_pin_challenge(request: Request) -> PendingPinChallenge | None:
    """Return the current mail PIN challenge from the session, clearing invalid state."""
    kind = request.session.get("pin_pending_kind")
    if kind is None:
        return None
    now = time.time()
    created_at = _session_timestamp(request.session.get("pin_pending_created_at"))
    user_id: int | None = None
    fingerprint: str | None = None
    identifier: str | None = None
    valid = created_at is not None and created_at <= now and now - created_at <= PIN_CHALLENGE_TTL_SECONDS
    if valid and kind == "second_factor":
        user_id = request.session.get("pin_pending_user_id")
        fingerprint = request.session.get("pin_pending_fingerprint")
        valid = isinstance(user_id, int) and user_id > 0 and isinstance(fingerprint, str) and bool(fingerprint)
    elif valid and kind == "login":
        identifier = request.session.get("pin_pending_identifier")
        valid = isinstance(identifier, str)
    else:
        valid = False
    if not valid:
        request.session.clear()
        return None
    return PendingPinChallenge(
        kind=kind,
        next_path=safe_redirect_path(str(request.session.get("pin_pending_next", "/"))),
        user_id=user_id,
        fingerprint=fingerprint,
        identifier=identifier,
    )


def initialize_user_session(request: Request, user: User) -> None:
    """Initialize a fresh authenticated user session.

    The user's password hash and OTP state derive a fingerprint stored in the
    cookie. On each subsequent request the fingerprint is re-verified against
    the database, so sessions are automatically invalidated after a DB reset,
    password change, or two-factor change.
    """
    now = time.time()
    request.session.clear()
    request.session.update({
        "user_id": user.id,
        "session_created_at": now,
        "session_last_activity": now,
        "user_fingerprint": user_session_fingerprint(user),
    })


def render_template(
    request: Request,
    template_name: str,
    *,
    current_user: User | None,
    context: dict[str, object] | None = None,
    status_code: int = 200,
) -> Response:
    """Render a template with protected framework context keys."""
    page_context = dict(context) if context else {}
    page_context.update({
        "request": request,
        "current_user": current_user,
        "csrf_token": ensure_csrf_token(request),
        "csp_nonce": ensure_csp_nonce(request),
        "optional_url_path_for": optional_url_path_for,
        "flashes": pop_flashes(request),
        "build_info": get_build_info(),
        "app_name": settings.app_name,
    })
    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context=page_context,
        status_code=status_code,
    )
