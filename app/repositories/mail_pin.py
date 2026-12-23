#!/usr/bin/env python3
#
# app/repositories/mail_pin.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from app.database.queries import fetch_one, select_columns
from app.database.session import DbSession
from app.models.base import encode_datetime
from app.models.entities import MailPinChallenge, _normalize_mail_pin_purpose

_CHALLENGE_COLUMNS = select_columns(MailPinChallenge)
_STALE_AFTER = timedelta(hours=1)


def _store_code(
    connection: sqlite3.Connection,
    user_id: int,
    purpose: str,
    code_digest: str,
    expires_at: datetime,
    now: datetime,
    max_requests: int,
    window: timedelta,
) -> bool:
    connection.execute(
        "DELETE FROM mail_pin_challenges WHERE created_at < ?",
        (encode_datetime(now - _STALE_AFTER),),
    )
    existing = fetch_one(
        connection,
        MailPinChallenge,
        f"SELECT {_CHALLENGE_COLUMNS} FROM mail_pin_challenges WHERE user_id = ?",
        (user_id,),
    )
    if existing is None:
        connection.execute(
            "INSERT INTO mail_pin_challenges "
            "(user_id, purpose, code_digest, expires_at, failed_attempts, request_count, window_started_at, created_at) "
            "VALUES (?, ?, ?, ?, 0, 1, ?, ?)",
            (
                user_id,
                purpose,
                code_digest,
                encode_datetime(expires_at),
                encode_datetime(now),
                encode_datetime(now),
            ),
        )
        return True
    if now - existing.window_started_at >= window:
        request_count, window_started_at = 1, now
    elif existing.request_count >= max_requests:
        return False
    else:
        request_count, window_started_at = (
            existing.request_count + 1,
            existing.window_started_at,
        )
    connection.execute(
        "UPDATE mail_pin_challenges SET purpose = ?, code_digest = ?, expires_at = ?, failed_attempts = 0, "
        "request_count = ?, window_started_at = ?, created_at = ? WHERE user_id = ?",
        (
            purpose,
            code_digest,
            encode_datetime(expires_at),
            request_count,
            encode_datetime(window_started_at),
            encode_datetime(now),
            user_id,
        ),
    )
    return True


def _register_attempt(
    connection: sqlite3.Connection,
    user_id: int,
    purpose: str,
    now: datetime,
    max_attempts: int,
) -> str | None:
    row = connection.execute(
        "UPDATE mail_pin_challenges SET failed_attempts = failed_attempts + 1 "
        "WHERE user_id = ? AND purpose = ? AND failed_attempts < ? AND expires_at > ? "
        "RETURNING code_digest",
        (user_id, purpose, max_attempts, encode_datetime(now)),
    ).fetchone()
    if row is None:
        # Rewrite one unchanged setting so a miss costs the same page write as a counted guess.
        connection.execute(
            "UPDATE app_settings SET value = value WHERE \"key\" = 'mail_pin_mode'"
        )
        return None
    return str(row[0])


def _redeem(
    connection: sqlite3.Connection,
    user_id: int,
    purpose: str,
    code_digest: str,
    now: datetime,
    max_attempts: int,
) -> bool:
    cursor = connection.execute(
        "DELETE FROM mail_pin_challenges "
        "WHERE user_id = ? AND purpose = ? AND code_digest = ? AND failed_attempts <= ? AND expires_at > ?",
        (user_id, purpose, code_digest, max_attempts, encode_datetime(now)),
    )
    return cursor.rowcount == 1


def _delete(connection: sqlite3.Connection, user_id: int) -> bool:
    return (
        connection.execute(
            "DELETE FROM mail_pin_challenges WHERE user_id = ?", (user_id,)
        ).rowcount
        > 0
    )


class MailPinRepository:
    """Storage of the one live mail PIN per account; the caller owns the commit."""

    async def issue(
        self,
        session: DbSession,
        *,
        user_id: int,
        purpose: str,
        code_digest: str,
        expires_at: datetime,
        now: datetime,
        max_requests: int,
        window: timedelta,
    ) -> bool:
        """Store a replacement code, or return False when the account hit its request limit."""
        return await session.write(
            _store_code,
            user_id,
            _normalize_mail_pin_purpose(purpose),
            code_digest,
            expires_at,
            now,
            max_requests,
            window,
        )

    async def register_attempt(
        self,
        session: DbSession,
        *,
        user_id: int,
        purpose: str,
        now: datetime,
        max_attempts: int,
    ) -> str | None:
        """Count one guess and return the stored digest, or None when no guess is left (still a write)."""
        return await session.write(
            _register_attempt,
            user_id,
            _normalize_mail_pin_purpose(purpose),
            now,
            max_attempts,
        )

    async def redeem(
        self,
        session: DbSession,
        *,
        user_id: int,
        purpose: str,
        code_digest: str,
        now: datetime,
        max_attempts: int,
    ) -> bool:
        """Delete the code; exactly one of several concurrent redemptions succeeds."""
        return await session.write(
            _redeem,
            user_id,
            _normalize_mail_pin_purpose(purpose),
            code_digest,
            now,
            max_attempts,
        )

    async def delete(self, session: DbSession, user_id: int) -> bool:
        return await session.write(_delete, user_id)

    async def get(self, session: DbSession, user_id: int) -> MailPinChallenge | None:
        return await session.read(
            fetch_one,
            MailPinChallenge,
            f"SELECT {_CHALLENGE_COLUMNS} FROM mail_pin_challenges WHERE user_id = ?",
            (user_id,),
        )


mail_pin_repository = MailPinRepository()
