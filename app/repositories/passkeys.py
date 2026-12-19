#!/usr/bin/env python3
#
# app/repositories/passkeys.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from app.database.queries import (
    fetch_all,
    fetch_one,
    fetch_value,
    insert_row,
    select_columns,
)
from app.database.session import DbSession
from app.models.base import encode_datetime
from app.models.entities import (
    Passkey,
    PasskeyChallenge,
    _normalize_ceremony,
    _normalize_challenge,
    _normalize_credential_id,
)


class DuplicatePasskeyError(ValueError):
    """Raised when a credential ID is already registered."""


class DuplicateChallengeError(ValueError):
    """Raised when a challenge value is already stored (replay)."""


_PASSKEY_COLUMNS = select_columns(Passkey)


def _insert_passkey(connection: sqlite3.Connection, passkey: Passkey) -> Passkey:
    try:
        return insert_row(connection, passkey)
    except sqlite3.IntegrityError as exc:
        raise DuplicatePasskeyError("Credential is already registered.") from exc


def _insert_challenge(connection: sqlite3.Connection, record: PasskeyChallenge) -> PasskeyChallenge:
    try:
        return insert_row(connection, record)
    except sqlite3.IntegrityError as exc:
        raise DuplicateChallengeError("Challenge already exists.") from exc


def _record_authentication(
    connection: sqlite3.Connection,
    passkey: Passkey,
    new_sign_count: int,
    used_at: datetime,
) -> bool:
    condition = "sign_count = 0" if new_sign_count == 0 else "sign_count < ?"
    params: tuple[object, ...] = (
        (new_sign_count, encode_datetime(used_at), passkey.id)
        if new_sign_count == 0
        else (new_sign_count, encode_datetime(used_at), passkey.id, new_sign_count)
    )
    cursor = connection.execute(
        f"UPDATE passkeys SET sign_count = ?, last_used_at = ? WHERE id = ? AND {condition}",
        params,
    )
    if not cursor.rowcount:
        return False
    passkey.sign_count = new_sign_count
    passkey.last_used_at = used_at
    return True


def _consume_challenge(
    connection: sqlite3.Connection,
    challenge: str,
    ceremony: str,
    now: datetime,
) -> tuple[bool, int | None]:
    row = connection.execute(
        "DELETE FROM passkey_challenges WHERE challenge = ? AND ceremony = ? AND expires_at > ? RETURNING user_id",
        (challenge, ceremony, encode_datetime(now)),
    ).fetchone()
    if row is None:
        return (False, None)
    return (True, row[0])


class PasskeyRepository:
    """Persistence for WebAuthn credentials and their ceremony challenges."""

    async def list_for_user(self, session: DbSession, user_id: int) -> Sequence[Passkey]:
        return await session.read(
            fetch_all,
            Passkey,
            f"SELECT {_PASSKEY_COLUMNS} FROM passkeys WHERE user_id = ? ORDER BY created_at DESC, id DESC",
            (user_id,),
        )

    async def count_for_user(self, session: DbSession, user_id: int) -> int:
        return int(await session.read(fetch_value, "SELECT count(*) FROM passkeys WHERE user_id = ?", (user_id,)))

    async def credential_ids_for_user(self, session: DbSession, user_id: int) -> list[str]:
        rows = await session.read(
            lambda connection: connection.execute(
                "SELECT credential_id FROM passkeys WHERE user_id = ?", (user_id,)
            ).fetchall()
        )
        return [row[0] for row in rows]

    async def exists_any(self, session: DbSession) -> bool:
        return await session.read(fetch_value, "SELECT id FROM passkeys LIMIT 1") is not None

    async def get_by_credential_id(
        self,
        session: DbSession,
        credential_id: str,
    ) -> Passkey | None:
        try:
            normalized_credential_id = _normalize_credential_id(credential_id)
        except ValueError:
            return None
        return await session.read(
            fetch_one,
            Passkey,
            f"SELECT {_PASSKEY_COLUMNS} FROM passkeys WHERE credential_id = ?",
            (normalized_credential_id,),
        )

    async def create(
        self,
        session: DbSession,
        *,
        user_id: int,
        credential_id: str,
        public_key: bytes,
        sign_count: int,
        device_name: str | None = None,
        transports: str | None = None,
    ) -> Passkey:
        if not isinstance(public_key, bytes) or not public_key:
            raise ValueError("public_key must be non-empty bytes.")
        passkey = Passkey(
            user_id=user_id,
            credential_id=credential_id,
            public_key=public_key,
            sign_count=sign_count,
            device_name=device_name,
            transports=transports,
        )
        return await session.write(_insert_passkey, passkey)

    async def delete_for_user(
        self,
        session: DbSession,
        *,
        passkey_id: int,
        user_id: int,
    ) -> bool:
        """Delete a passkey, scoped to its owner so IDs cannot be probed."""
        return await session.write(
            lambda connection: connection.execute(
                "DELETE FROM passkeys WHERE id = ? AND user_id = ?", (passkey_id, user_id)
            ).rowcount
            > 0
        )

    async def record_authentication(
        self,
        session: DbSession,
        passkey: Passkey,
        *,
        new_sign_count: int,
        used_at: datetime,
    ) -> bool:
        """Store a strictly increasing signature counter and the usage timestamp.

        A regression (or a replayed assertion) leaves the counter untouched and
        returns False. Authenticators that always report 0 are allowed, since
        WebAuthn permits omitting the counter entirely.
        """
        if new_sign_count < 0:
            raise ValueError("new_sign_count must be non-negative.")
        return await session.write(_record_authentication, passkey, new_sign_count, used_at)

    async def store_challenge(
        self,
        session: DbSession,
        *,
        challenge: str,
        ceremony: str,
        user_id: int | None,
        expires_at: datetime,
    ) -> PasskeyChallenge:
        normalized_ceremony = _normalize_ceremony(ceremony)
        if normalized_ceremony == "registration" and user_id is None:
            raise ValueError("A registration challenge requires a user_id.")
        record = PasskeyChallenge(
            challenge=_normalize_challenge(challenge),
            ceremony=normalized_ceremony,
            user_id=user_id,
            expires_at=expires_at,
        )
        return await session.write(_insert_challenge, record)

    async def consume_challenge(
        self,
        session: DbSession,
        *,
        challenge: str,
        ceremony: str,
        now: datetime,
    ) -> tuple[bool, int | None]:
        """Atomically delete an unexpired challenge and return its bound user.

        Returns ``(False, None)`` when the challenge is unknown, expired, was
        issued for a different ceremony, or has already been consumed.
        """
        normalized_ceremony = _normalize_ceremony(ceremony)
        try:
            normalized_challenge = _normalize_challenge(challenge)
        except ValueError:
            return (False, None)
        return await session.write(_consume_challenge, normalized_challenge, normalized_ceremony, now)

    async def purge_expired_challenges(self, session: DbSession, now: datetime) -> int:
        return await session.write(
            lambda connection: connection.execute(
                "DELETE FROM passkey_challenges WHERE expires_at <= ?", (encode_datetime(now),)
            ).rowcount
        )


passkey_repository = PasskeyRepository()
