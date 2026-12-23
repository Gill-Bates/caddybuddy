#!/usr/bin/env python3
#
# app/repositories/app_settings.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import sqlite3

from app.config.settings import DEFAULT_CADDY_ADMIN_URL, DEFAULT_CADDYFILE_PATH
from app.database.queries import fetch_one, select_columns
from app.database.session import DbSession
from app.models.base import encode_datetime, utc_now
from app.models.entities import AppSetting

DEFAULTS: dict[str, str] = {
    "caddy_api_url": DEFAULT_CADDY_ADMIN_URL,
    "caddyfile_path": str(DEFAULT_CADDYFILE_PATH),
    "maintenance_page_html": (
        "<h1>This Service is currently not available</h1>"
        "<p>Please try again later.</p>"
    ),
    "rate_limit_enabled": "true",
    "ssllabs_email": "",
    "ssllabs_history_retention_days": "0",
    "mail_pin_mode": "off",
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_security": "starttls",
    "smtp_verify_certificate": "true",
    "smtp_username": "",
    "smtp_password": "",
    "smtp_sender_address": "",
    "smtp_sender_name": "CaddyBuddy",
    "smtp_test_fingerprint": "",
}


def _validate_setting_key(key: str) -> str:
    normalized = key.strip().lower()
    if normalized not in DEFAULTS:
        raise ValueError(f"Unknown app setting key: {key!r}")
    return normalized


_APP_SETTING_COLUMNS = select_columns(AppSetting)


def _upsert_app_setting(connection: sqlite3.Connection, key: str, value: str) -> AppSetting:
    now = encode_datetime(utc_now())
    connection.execute(
        "INSERT INTO app_settings (\"key\", value, created_at, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (\"key\") DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, now, now),
    )
    setting = fetch_one(connection, AppSetting, f'SELECT {_APP_SETTING_COLUMNS} FROM app_settings WHERE "key" = ?', (key,))
    assert setting is not None
    return setting


def _delete_app_setting(connection: sqlite3.Connection, key: str) -> bool:
    return connection.execute('DELETE FROM app_settings WHERE "key" = ?', (key,)).rowcount > 0


class AppSettingsRepository:
    async def get(self, session: DbSession, key: str) -> str:
        """Get a setting value, returning default if not set."""
        normalized_key = _validate_setting_key(key)
        rows = await session.read(
            lambda connection: connection.execute(
                'SELECT value FROM app_settings WHERE "key" = ?', (normalized_key,)
            ).fetchone()
        )
        return rows[0] if rows is not None else DEFAULTS[normalized_key]

    async def get_all(self, session: DbSession) -> dict[str, str]:
        """Get all settings as a dict, with defaults for missing keys."""
        rows = await session.read(
            lambda connection: connection.execute('SELECT "key", value FROM app_settings').fetchall()
        )
        stored = {row[0]: row[1] for row in rows if row[0] in DEFAULTS}
        return {**DEFAULTS, **stored}

    async def set(self, session: DbSession, key: str, value: str) -> AppSetting:
        """Set a setting value, creating or updating as needed."""
        return await session.write(_upsert_app_setting, _validate_setting_key(key), value)

    async def delete(self, session: DbSession, key: str) -> bool:
        """Delete a setting, reverting to default. Returns True if existed."""
        return await session.write(_delete_app_setting, _validate_setting_key(key))


app_settings_repository = AppSettingsRepository()
