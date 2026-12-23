#!/usr/bin/env python3
#
# app/models/entities.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar
from urllib.parse import urlsplit

from app.models.base import (
    BOOL,
    DATETIME,
    JSON,
    Model,
    TimestampMixin,
    Validators,
    utc_now,
)
from app.schemas.ssllabs import (
    SSLLABS_SCAN_STATUSES,
)
from app.utils.caddyfile import normalize_caddy_directives
from app.utils.domains import normalize_domain_list
from app.utils.parsing import SIMPLE_EMAIL_PATTERN
from app.utils.ssllabs import (
    normalize_ssllabs_schedule_frequency,
    validate_ssllabs_host,
)

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$", re.ASCII)
_SIMPLE_EMAIL_RE = re.compile(SIMPLE_EMAIL_PATTERN, re.ASCII)
_USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,48}[A-Za-z0-9])?$", re.ASCII)
_SSLLABS_GRADE_RE = re.compile(r"^(?:A\+|A-|[A-F]|T|M|Mixed)$", re.ASCII)
_SYNC_EVENT_STATUSES = (
    "synced",
    "sync_failed",
    "validation_failed",
    "no_change",
    "onboarding_failed",
)
_USER_ROLES = ("user", "admin")
_BASE64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$", re.ASCII)
_CONTROL_CHARACTERS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MAX_CREDENTIAL_ID_LENGTH = 512
_MAX_CHALLENGE_LENGTH = 512
_MAX_DEVICE_NAME_LENGTH = 100

PASSKEY_CEREMONIES = ("registration", "authentication")
MAIL_PIN_PURPOSES = ("enroll", "login")


def _sql_string_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _normalize_site_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("site_name cannot be empty")
    if "\n" in normalized or "\r" in normalized:
        raise ValueError("site_name must not contain newlines")
    return normalized


def _normalize_username(value: str) -> str:
    normalized = value.strip()
    if _USERNAME_RE.fullmatch(normalized) is None:
        raise ValueError("invalid username")
    return normalized


def _normalize_email(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if not normalized:
        return None
    if _SIMPLE_EMAIL_RE.fullmatch(normalized) is None:
        raise ValueError("invalid email address")
    return normalized


def _normalize_base64url(value: str, *, field: str, max_length: int) -> str:
    """Validate an unpadded base64url token used as a WebAuthn identifier."""
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field} cannot be empty")
    if len(normalized) > max_length:
        raise ValueError(f"{field} is too long")
    if _BASE64URL_RE.fullmatch(normalized) is None:
        raise ValueError(f"{field} must be unpadded base64url")
    return normalized


def _normalize_credential_id(value: str) -> str:
    return _normalize_base64url(
        value,
        field="credential_id",
        max_length=_MAX_CREDENTIAL_ID_LENGTH,
    )


def _normalize_challenge(value: str) -> str:
    return _normalize_base64url(
        value,
        field="challenge",
        max_length=_MAX_CHALLENGE_LENGTH,
    )


def _normalize_ceremony(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in PASSKEY_CEREMONIES:
        raise ValueError(f"Invalid passkey ceremony: {value!r}")
    return normalized


def _normalize_mail_pin_purpose(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in MAIL_PIN_PURPOSES:
        raise ValueError(f"Invalid mail PIN purpose: {value!r}")
    return normalized


def _normalize_device_name(value: str | None) -> str | None:
    """Return a trimmed, control-character-free device label, or None."""
    if value is None:
        return None
    normalized = _CONTROL_CHARACTERS_RE.sub("", value).strip()
    if not normalized:
        return None
    if len(normalized) > _MAX_DEVICE_NAME_LENGTH:
        raise ValueError(f"device_name must not exceed {_MAX_DEVICE_NAME_LENGTH} characters")
    return normalized


def _normalize_upstream_url(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("upstream_url cannot be empty")
    if "\n" in normalized or "\r" in normalized:
        raise ValueError("upstream_url must not contain newlines")
    if _CONTROL_CHARACTERS_RE.search(normalized):
        raise ValueError("upstream_url must not contain control characters")

    parsed = urlsplit(normalized)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("upstream_url must use http or https")
    if not parsed.hostname:
        raise ValueError("upstream_url must include a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("upstream_url must not include credentials")
    try:
        _ = parsed.port
    except ValueError:
        raise ValueError("upstream_url has an invalid port") from None
    if parsed.query or parsed.fragment:
        raise ValueError("upstream_url must not include query or fragment")
    if parsed.path not in {"", "/"}:
        raise ValueError("upstream_url must not include a path")
    return normalized


def _normalize_sha256(value: str) -> str:
    normalized = value.strip().lower()
    if _SHA256_RE.fullmatch(normalized) is None:
        raise ValueError("invalid sha256")
    return normalized


def _normalize_sync_event_status(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in _SYNC_EVENT_STATUSES:
        raise ValueError("invalid caddy sync event status")
    return normalized


def _normalize_ssllabs_scan_status(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in SSLLABS_SCAN_STATUSES:
        raise ValueError("invalid ssllabs scan status")
    return normalized


def _normalize_ssllabs_grade(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if _SSLLABS_GRADE_RE.fullmatch(normalized) is None:
        raise ValueError("invalid ssllabs grade")
    return normalized


_APP_SETTING_KEYS = (
    "caddy_api_url",
    "caddyfile_path",
    "maintenance_page_html",
    "rate_limit_enabled",
    "ssllabs_email",
    "ssllabs_history_retention_days",
    "mail_pin_mode",
    "smtp_host",
    "smtp_port",
    "smtp_security",
    "smtp_verify_certificate",
    "smtp_username",
    "smtp_password",
    "smtp_sender_address",
    "smtp_sender_name",
    "smtp_test_fingerprint",
)


def _normalize_user_role(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in _USER_ROLES:
        raise ValueError("invalid user role")
    return normalized


def _normalize_app_setting_key(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in _APP_SETTING_KEYS:
        raise ValueError(f"Invalid setting key: {value!r}")
    return normalized


def _non_negative(field: str) -> Callable[[int], int]:

    def check(value: int) -> int:
        if value < 0:
            raise ValueError(f"{field} must be non-negative")
        return value

    return check


def _normalize_directives(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = normalize_caddy_directives(value)
    return normalized or None


def _normalize_config_sha256(value: str | None) -> str | None:
    return None if value is None else _normalize_sha256(value)


def _required_ssllabs_grade(value: str) -> str:
    normalized = _normalize_ssllabs_grade(value)
    if normalized is None:
        raise ValueError("ssllabs rank history grade is required")
    return normalized


@dataclass(eq=False, kw_only=True)
class User(TimestampMixin, Model):
    __table__ = "users"
    __validators__: ClassVar[Validators] = {
        "username": _normalize_username,
        "role": _normalize_user_role,
        "email": _normalize_email,
    }

    id: int | None = None
    username: str
    email: str | None = None
    password_hash: str
    role: str = "user"
    is_active: bool = field(default=True, metadata=BOOL)
    last_login: datetime | None = field(default=None, metadata=DATETIME)
    otp_secret: str | None = None
    otp_enabled: bool = field(default=False, metadata=BOOL)
    otp_recovery_codes: str | None = None
    otp_last_verified_counter: int | None = None
    mail_pin_enabled: bool = field(default=False, metadata=BOOL)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


@dataclass(eq=False, kw_only=True)
class Passkey(Model):
    """A registered WebAuthn credential (passkey) belonging to a user."""

    __table__ = "passkeys"
    __validators__: ClassVar[Validators] = {
        "credential_id": _normalize_credential_id,
        "device_name": _normalize_device_name,
        "sign_count": _non_negative("sign_count"),
    }

    id: int | None = None
    user_id: int
    credential_id: str
    public_key: bytes
    sign_count: int = 0
    device_name: str | None = None
    transports: str | None = None
    created_at: datetime = field(default_factory=utc_now, metadata=DATETIME)
    last_used_at: datetime | None = field(default=None, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class PasskeyChallenge(Model):
    """Short-lived WebAuthn ceremony challenge.

    Challenges are stored instead of held in memory so a ceremony survives a
    worker switch, and so consuming one is a single atomic delete that cannot be
    replayed.
    """

    __table__ = "passkey_challenges"
    __validators__: ClassVar[Validators] = {
        "challenge": _normalize_challenge,
        "ceremony": _normalize_ceremony,
    }

    challenge: str
    ceremony: str
    user_id: int | None = None
    expires_at: datetime = field(metadata=DATETIME)
    created_at: datetime = field(default_factory=utc_now, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class MailPinChallenge(Model):
    """The one live mail PIN of an account, stored only as a keyed digest.
    The request counter and window survive a replacement of the code so the
    per-account request limit holds across re-issues.
    """
    __table__ = "mail_pin_challenges"
    __validators__: ClassVar[Validators] = {
        "purpose": _normalize_mail_pin_purpose,
        "failed_attempts": _non_negative("failed_attempts"),
    }
    id: int | None = None
    user_id: int
    purpose: str
    code_digest: str
    expires_at: datetime = field(metadata=DATETIME)
    failed_attempts: int = 0
    request_count: int = 1
    window_started_at: datetime = field(default_factory=utc_now, metadata=DATETIME)
    created_at: datetime = field(default_factory=utc_now, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class CaddyBuddyState(Model):
    __table__ = "caddybuddy_state"

    key: str
    value: str
    updated_at: datetime = field(default_factory=utc_now, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class CaddyfileSnapshot(Model):
    __table__ = "caddyfile_snapshots"
    __validators__: ClassVar[Validators] = {"sha256": _normalize_sha256}

    id: int | None = None
    content: str
    sha256: str
    source_path: str
    created_at: datetime = field(default_factory=utc_now, metadata=DATETIME)
    imported_by: str = "onboarding"


@dataclass(eq=False, kw_only=True)
class CaddyConfigVersion(Model):
    __table__ = "caddy_config_versions"
    __validators__: ClassVar[Validators] = {"sha256": _normalize_sha256}

    id: int | None = None
    rendered_config: str
    sha256: str
    synced_at: datetime | None = field(default=None, metadata=DATETIME)
    created_at: datetime = field(default_factory=utc_now, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class CaddySyncEvent(Model):
    __table__ = "caddy_sync_events"
    __validators__: ClassVar[Validators] = {
        "status": _normalize_sync_event_status,
        "config_sha256": _normalize_config_sha256,
    }

    id: int | None = None
    status: str
    config_sha256: str | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=utc_now, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class Site(TimestampMixin, Model):
    """A single managed Caddy site."""

    __table__ = "caddy_sites"
    __validators__: ClassVar[Validators] = {
        "site_name": _normalize_site_name,
        "domain": normalize_domain_list,
        "upstream_url": _normalize_upstream_url,
        "caddy_directives": _normalize_directives,
    }

    id: int | None = None
    site_name: str
    domain: str
    upstream_url: str
    caddy_directives: str | None = None
    enabled: bool = field(default=True, metadata=BOOL)
    maintenance_mode: bool = field(default=False, metadata=BOOL)


@dataclass(eq=False, kw_only=True)
class SslLabsTarget(TimestampMixin, Model):
    __table__ = "ssllabs_targets"
    __validators__: ClassVar[Validators] = {
        "host": validate_ssllabs_host,
        "schedule_frequency": normalize_ssllabs_schedule_frequency,
    }

    id: int | None = None
    site_id: int
    host: str
    schedule_frequency: str | None = None
    next_scheduled_at: datetime | None = field(default=None, metadata=DATETIME)
    last_scan_started_at: datetime | None = field(default=None, metadata=DATETIME)
    last_scan_completed_at: datetime | None = field(default=None, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class SslLabsScan(Model):
    __table__ = "ssllabs_scans"
    __validators__: ClassVar[Validators] = {
        "host": validate_ssllabs_host,
        "status": _normalize_ssllabs_scan_status,
        "grade": _normalize_ssllabs_grade,
        "endpoint_count": _non_negative("endpoint_count"),
    }

    id: int | None = None
    target_id: int
    site_id: int
    host: str
    status: str = "queued"
    grade: str | None = None
    endpoint_count: int = 0
    started_at: datetime = field(default_factory=utc_now, metadata=DATETIME)
    completed_at: datetime | None = field(default=None, metadata=DATETIME)
    next_poll_at: datetime | None = field(default=None, metadata=DATETIME)
    error_code: str | None = None
    error_message: str | None = None
    result_json: dict[str, object] | None = field(default=None, metadata=JSON)


@dataclass(eq=False, kw_only=True)
class SslLabsRankHistory(Model):
    """Append-only SSL Labs grade history for the dashboard distribution chart.

    Intentionally has no foreign key so history survives target/site deletion; the
    retention setting prunes old rows instead.
    """

    __table__ = "ssllabs_rank_history"
    __validators__: ClassVar[Validators] = {
        "host": validate_ssllabs_host,
        "grade": _required_ssllabs_grade,
    }

    id: int | None = None
    host: str
    grade: str
    rank: int
    recorded_at: datetime = field(default_factory=utc_now, metadata=DATETIME)


@dataclass(eq=False, kw_only=True)
class AppSetting(TimestampMixin, Model):
    """Key-value storage for application configuration."""

    __table__ = "app_settings"
    __validators__: ClassVar[Validators] = {"key": _normalize_app_setting_key}

    id: int | None = None
    key: str
    value: str
