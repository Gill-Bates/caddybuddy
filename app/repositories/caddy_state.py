#!/usr/bin/env python3
#
# app/repositories/caddy_state.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import sqlite3
from datetime import datetime

from app.database.queries import fetch_one, insert_row, select_columns, update_row
from app.database.session import DbSession
from app.models.base import encode_datetime, utc_now
from app.models.entities import (
    CaddyBuddyState,
    CaddyConfigVersion,
    CaddyfileSnapshot,
    CaddySyncEvent,
)

_STATE_COLUMNS = select_columns(CaddyBuddyState)
_SNAPSHOT_COLUMNS = select_columns(CaddyfileSnapshot)
_VERSION_COLUMNS = select_columns(CaddyConfigVersion)


def _get_state(connection: sqlite3.Connection, key: str) -> CaddyBuddyState | None:
    return fetch_one(connection, CaddyBuddyState, f'SELECT {_STATE_COLUMNS} FROM caddybuddy_state WHERE "key" = ?', (key,))


def _set_state(connection: sqlite3.Connection, key: str, value: str) -> None:
    connection.execute(
        'INSERT INTO caddybuddy_state ("key", value, updated_at) VALUES (?, ?, ?) '
        'ON CONFLICT ("key") DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at',
        (key, value, encode_datetime(utc_now())),
    )


def _ensure_snapshot(
    connection: sqlite3.Connection,
    content: str,
    sha256: str,
    source_path: str,
) -> CaddyfileSnapshot:
    existing = fetch_one(
        connection, CaddyfileSnapshot, f"SELECT {_SNAPSHOT_COLUMNS} FROM caddyfile_snapshots WHERE sha256 = ?", (sha256,)
    )
    if existing is not None:
        return existing
    snapshot = CaddyfileSnapshot(content=content, sha256=sha256, source_path=source_path, imported_by="onboarding")
    return insert_row(connection, snapshot)


def _ensure_config_version(connection: sqlite3.Connection, rendered_config: str, sha256: str) -> CaddyConfigVersion:
    existing = fetch_one(
        connection, CaddyConfigVersion, f"SELECT {_VERSION_COLUMNS} FROM caddy_config_versions WHERE sha256 = ?", (sha256,)
    )
    if existing is not None:
        return existing
    return insert_row(connection, CaddyConfigVersion(rendered_config=rendered_config, sha256=sha256))


class CaddyStateRepository:
    """Persistence for the Caddy key-value state, Caddyfile snapshots, rendered versions and sync events."""

    async def get_state(self, session: DbSession, key: str) -> CaddyBuddyState | None:
        return await session.read(_get_state, key)

    async def lock_state(self, session: DbSession, key: str) -> CaddyBuddyState | None:
        """Read a state row after taking the write lock, so the caller can update it race-free."""
        return await session.write(_get_state, key)

    async def set_state(self, session: DbSession, key: str, value: str) -> None:
        await session.write(_set_state, key, value)

    async def delete_state(self, session: DbSession, key: str) -> None:
        await session.write(lambda connection: connection.execute('DELETE FROM caddybuddy_state WHERE "key" = ?', (key,)))

    async def get_snapshot_by_sha256(self, session: DbSession, sha256: str) -> CaddyfileSnapshot | None:
        return await session.read(
            fetch_one, CaddyfileSnapshot, f"SELECT {_SNAPSHOT_COLUMNS} FROM caddyfile_snapshots WHERE sha256 = ?", (sha256,)
        )

    async def ensure_snapshot(
        self,
        session: DbSession,
        *,
        content: str,
        sha256: str,
        source_path: str,
    ) -> CaddyfileSnapshot:
        return await session.write(_ensure_snapshot, content, sha256, source_path)

    async def ensure_config_version(
        self,
        session: DbSession,
        *,
        rendered_config: str,
        sha256: str,
    ) -> CaddyConfigVersion:
        return await session.write(_ensure_config_version, rendered_config, sha256)

    async def mark_version_synced(self, session: DbSession, version: CaddyConfigVersion, when: datetime) -> None:
        version.synced_at = when
        await session.write(update_row, version)

    async def record_sync_event(
        self,
        session: DbSession,
        *,
        status: str,
        config_sha256: str | None = None,
        error: str | None = None,
    ) -> None:
        await session.write(insert_row, CaddySyncEvent(status=status, config_sha256=config_sha256, error=error))


caddy_state_repository = CaddyStateRepository()
