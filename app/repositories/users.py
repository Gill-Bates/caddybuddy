#!/usr/bin/env python3
#
# app/repositories/users.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from app.database.queries import (
    fetch_one,
    fetch_value,
    insert_row,
    select_columns,
    update_row,
)
from app.database.session import DbSession
from app.models.entities import _USER_ROLES, User
from app.models.entities import _normalize_email as _normalize_email_strict
from app.models.entities import _normalize_username as _normalize_username_strict

_BCRYPT_HASH_RE = re.compile(r"^\$2[aby]\$(?P<cost>\d{2})\$[./A-Za-z0-9]{53}$")
_MIN_BCRYPT_COST = 12
_MAX_BCRYPT_COST = 31


class DuplicateUserError(ValueError):
    """Raised when a user collides with an existing username or email."""


def _normalize_username(username: str) -> str:
    """Normalize a username using the same rules the User model enforces.

    Reusing the model's validator keeps lookups and inserts on a single
    canonical definition of a valid username, so a query can never target a
    username string that the model would reject on insert.
    """
    if not username.strip():
        raise ValueError("Username must not be empty.")
    return _normalize_username_strict(username)


def _normalize_email(email: str | None) -> str | None:
    if email is None:
        return None
    normalized = email.strip().lower()
    return normalized or None


def _validate_password_hash(password_hash: str) -> str:
    normalized = password_hash.strip()
    match = _BCRYPT_HASH_RE.fullmatch(normalized)
    if match is None:
        raise ValueError("password_hash must be a bcrypt hash.")
    cost = int(match.group("cost"))
    if cost < _MIN_BCRYPT_COST or cost > _MAX_BCRYPT_COST:
        raise ValueError(
            f"bcrypt cost must be between {_MIN_BCRYPT_COST} and {_MAX_BCRYPT_COST}."
        )
    return normalized


def _validate_user_role(role: str) -> str:
    normalized = role.strip().lower()
    if normalized not in _USER_ROLES:
        raise ValueError(f"Invalid user role: {role!r}. Must be one of: {', '.join(sorted(_USER_ROLES))}.")
    return normalized


def _is_duplicate_user_integrity_error(exc: sqlite3.IntegrityError) -> bool:
    message = str(exc).lower()
    return "unique" in message and ("users.username" in message or "users.email" in message)


_USER_COLUMNS = select_columns(User)


def _insert_user(connection: sqlite3.Connection, user: User) -> User:
    try:
        return insert_row(connection, user)
    except sqlite3.IntegrityError as exc:
        if _is_duplicate_user_integrity_error(exc):
            raise DuplicateUserError("User already exists.") from exc
        raise


def _set_email(connection: sqlite3.Connection, user: User, email: str) -> bool:
    try:
        return _conditional_update(connection, user, {"email": email, "mail_pin_enabled": False}, "1 = 1")
    except sqlite3.IntegrityError as exc:
        if _is_duplicate_user_integrity_error(exc):
            raise DuplicateUserError("User already exists.") from exc
        raise


def _clear_mail_pin_for_all(connection: sqlite3.Connection) -> int:
    return connection.execute("UPDATE users SET mail_pin_enabled = 0 WHERE mail_pin_enabled = 1").rowcount


def _save_user(connection: sqlite3.Connection, user: User) -> User:
    update_row(connection, user)
    return user


def _conditional_update(
    connection: sqlite3.Connection,
    user: User,
    assignments: dict[str, object],
    condition: str,
    condition_params: tuple[object, ...] = (),
) -> bool:
    """Apply ``assignments`` only while ``condition`` holds and mirror them on ``user``.

    Column names come from the callers in this module, never from input.
    """
    set_clause = ", ".join(f'"{name}" = ?' for name in assignments)
    values = tuple(
        int(value) if isinstance(value, bool) else value for value in assignments.values()
    )
    cursor = connection.execute(
        f"UPDATE users SET {set_clause} WHERE id = ? AND {condition}",
        (*values, user.id, *condition_params),
    )
    if not cursor.rowcount:
        return False
    for name, value in assignments.items():
        object.__setattr__(user, name, value)
    return True


class UserRepository:
    async def count(self, session: DbSession) -> int:
        return int(await session.read(fetch_value, "SELECT count(*) FROM users"))

    async def exists_any(self, session: DbSession) -> bool:
        return await session.read(fetch_value, "SELECT id FROM users LIMIT 1") is not None

    async def get_by_id(self, session: DbSession, user_id: int) -> User | None:
        return await session.read(fetch_one, User, f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", (user_id,))

    async def get_by_username(self, session: DbSession, username: str) -> User | None:
        normalized_username = _normalize_username(username)
        return await session.read(
            fetch_one,
            User,
            f"SELECT {_USER_COLUMNS} FROM users WHERE username = ?",
            (normalized_username,),
        )

    async def get_by_email(self, session: DbSession, email: str) -> User | None:
        normalized_email = _normalize_email(email)
        if normalized_email is None:
            return None
        return await session.read(
            fetch_one,
            User,
            f"SELECT {_USER_COLUMNS} FROM users WHERE email = ?",
            (normalized_email,),
        )

    async def create(
        self,
        session: DbSession,
        *,
        username: str,
        email: str | None,
        password_hash: str,
        role: str = "user",
        is_active: bool = True,
    ) -> User:
        normalized_username = _normalize_username(username)
        normalized_email = _normalize_email(email)
        normalized_password_hash = _validate_password_hash(password_hash)
        normalized_role = _validate_user_role(role)
        user = User(
            username=normalized_username,
            email=normalized_email,
            password_hash=normalized_password_hash,
            role=normalized_role,
            is_active=is_active,
        )
        return await session.write(_insert_user, user)

    async def update_last_login(
        self,
        session: DbSession,
        user: User,
        when: datetime,
    ) -> User:
        if when.tzinfo is None or when.utcoffset() is None:
            raise ValueError("last_login must be timezone-aware.")
        user.last_login = when
        return await session.write(_save_user, user)

    async def update_password(
        self,
        session: DbSession,
        user: User,
        password_hash: str,
    ) -> User:
        """Update user's password hash."""
        user.password_hash = _validate_password_hash(password_hash)
        return await session.write(_save_user, user)

    async def start_otp_enrollment(
        self,
        session: DbSession,
        user: User,
        encrypted_secret: str,
    ) -> bool:
        """Persist a replacement OTP secret only while OTP is disabled."""
        return await session.write(
            _conditional_update,
            user,
            {"otp_secret": encrypted_secret, "otp_recovery_codes": None, "otp_last_verified_counter": None},
            "otp_enabled = 0 AND mail_pin_enabled = 0",
        )

    async def confirm_otp_enrollment(
        self,
        session: DbSession,
        user: User,
        *,
        encrypted_secret: str,
        recovery_codes: str,
        counter: int,
    ) -> bool:
        """Enable a pending OTP secret after its first valid verification."""
        return await session.write(
            _conditional_update,
            user,
            {"otp_enabled": True, "otp_recovery_codes": recovery_codes, "otp_last_verified_counter": counter},
            "otp_enabled = 0 AND mail_pin_enabled = 0 AND otp_secret = ?",
            (encrypted_secret,),
        )

    async def consume_otp_counter(
        self,
        session: DbSession,
        user: User,
        counter: int,
    ) -> bool:
        """Atomically record a newer TOTP counter to prevent code replay."""
        return await session.write(
            _conditional_update,
            user,
            {"otp_last_verified_counter": counter},
            "otp_enabled = 1 AND (otp_last_verified_counter IS NULL OR otp_last_verified_counter < ?)",
            (counter,),
        )

    async def consume_recovery_code(
        self,
        session: DbSession,
        user: User,
        *,
        previous_codes: str | None,
        remaining_codes: str,
    ) -> bool:
        """Atomically replace recovery hashes after consuming one code."""
        if previous_codes is None:
            condition, params = "otp_enabled = 1 AND otp_recovery_codes IS NULL", ()
        else:
            condition, params = "otp_enabled = 1 AND otp_recovery_codes = ?", (previous_codes,)
        return await session.write(
            _conditional_update,
            user,
            {"otp_recovery_codes": remaining_codes},
            condition,
            params,
        )

    async def disable_otp(self, session: DbSession, user: User) -> bool:
        """Remove every OTP credential and replay marker for a user."""
        return await session.write(
            _conditional_update,
            user,
            {
                "otp_secret": None,
                "otp_enabled": False,
                "otp_recovery_codes": None,
                "otp_last_verified_counter": None,
            },
            "1 = 1",
        )


    async def enable_mail_pin(self, session: DbSession, user: User) -> bool:
        """Enable mail PIN only while neither second factor is active, dropping a pending TOTP secret."""
        return await session.write(
            _conditional_update,
            user,
            {
                "mail_pin_enabled": True,
                "otp_secret": None,
                "otp_recovery_codes": None,
                "otp_last_verified_counter": None,
            },
            "otp_enabled = 0 AND mail_pin_enabled = 0",
        )

    async def disable_mail_pin(self, session: DbSession, user: User) -> bool:
        return await session.write(_conditional_update, user, {"mail_pin_enabled": False}, "1 = 1")

    async def set_email(self, session: DbSession, user: User, email: str) -> bool:
        """Replace the address and drop mail PIN, because the new mailbox is unproven."""
        normalized_email = _normalize_email_strict(email)
        if normalized_email is None:
            raise ValueError("Email must not be empty.")
        return await session.write(_set_email, user, normalized_email)

    async def clear_mail_pin_for_all(self, session: DbSession) -> int:
        return await session.write(_clear_mail_pin_for_all)


user_repository = UserRepository()
