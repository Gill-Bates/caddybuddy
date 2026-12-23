#!/usr/bin/env python3
#
# tests/test_app_settings_repository.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.models.entities import _APP_SETTING_KEYS
from app.repositories.app_settings import DEFAULTS, AppSettingsRepository
from tests.db_support import create_test_session_factory


class AppSettingsRepositoryTests(unittest.IsolatedAsyncioTestCase):
    def test_defaults_cover_exactly_the_model_key_set(self) -> None:
        self.assertEqual(set(DEFAULTS), set(_APP_SETTING_KEYS))

    async def test_get_rejects_unknown_key(self) -> None:
        repository = AppSettingsRepository()
        session = SimpleNamespace()

        with self.assertRaisesRegex(ValueError, "Unknown app setting key"):
            await repository.get(session, "unknown_key")

    async def test_get_all_filters_unknown_rows(self) -> None:
        repository = AppSettingsRepository()
        session = SimpleNamespace(
            read=AsyncMock(
                return_value=[
                    ("caddy_api_url", "http://localhost:2019"),
                    ("unexpected", "ignored"),
                ]
            )
        )
        settings = await repository.get_all(session)

        self.assertEqual(settings["caddy_api_url"], "http://localhost:2019")
        self.assertNotIn("unexpected", settings)


class AppSettingsRepositoryIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        database_path = Path(self._temp_dir.name) / "settings.db"
        self.session_factory = create_test_session_factory(database_path)

    async def asyncTearDown(self) -> None:
        self.session_factory.close()
        self._temp_dir.cleanup()

    async def test_every_default_key_can_be_stored_in_a_fresh_database(self) -> None:
        repository = AppSettingsRepository()
        async with self.session_factory() as session:
            for key in DEFAULTS:
                await repository.set(session, key, "stored")
            await session.commit()
            self.assertEqual(set((await repository.get_all(session)).values()), {"stored"})
    async def test_set_upserts_existing_setting(self) -> None:
        repository = AppSettingsRepository()

        async with self.session_factory() as session:
            first = await repository.set(session, "caddy_api_url", "http://localhost:2019")
            await session.commit()

        async with self.session_factory() as session:
            second = await repository.set(session, "caddy_api_url", "http://127.0.0.1:2019")
            await session.commit()

            stored = await repository.get(session, "caddy_api_url")

        self.assertEqual(first.id, second.id)
        self.assertEqual(stored, "http://127.0.0.1:2019")


if __name__ == "__main__":
    unittest.main()