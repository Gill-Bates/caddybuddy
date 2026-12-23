#!/usr/bin/env python3
#
# tests/test_ui_about.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.config.settings import get_settings
from tests.env_overrides import ModuleEnv

_ENV = ModuleEnv()

from fastapi.testclient import TestClient
from gillbates_github_release_checker import ReleaseHttpStatusError, ReleaseNetworkError

from app.routers.ui.about import router as about_router
from tests.ui_test_app import build_ui_test_app


def tearDownModule() -> None:
    _ENV.restore()


def _timeout_error() -> ReleaseNetworkError:
    error = ReleaseNetworkError("timed out")
    error.__cause__ = TimeoutError("t")
    return error


class UpdateCheckCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        import app.services.about as about_module

        for name in ("_update_check_force_after", "_update_check_blocked_until"):
            patcher = patch.object(about_module, name, 0.0)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_transient_failure_keeps_known_update_result(self) -> None:
        import app.services.about as about_module

        good = {
            "update_available": True,
            "current_version": "1.0.0",
            "latest_version": "2.0.0",
            "release_url": "https://example.invalid/r",
            "published_at": None,
            "error": None,
        }
        with (
            patch.object(about_module, "_update_check_cache", good),
            patch.object(about_module, "_update_check_time", 0.0),
            patch.object(about_module, "get_build_info", return_value={"version": "1.0.0"}),
            patch.object(about_module, "fetch_latest_release", side_effect=_timeout_error()),
        ):
            result = about_module._check_for_updates_blocking(force=True)
            self.assertIs(result, good)
            self.assertIs(about_module._update_check_cache, good)

    def test_failure_is_cached_when_no_good_result_exists(self) -> None:
        import app.services.about as about_module

        with (
            patch.object(about_module, "_update_check_cache", None),
            patch.object(about_module, "_update_check_time", 0.0),
            patch.object(about_module, "get_build_info", return_value={"version": "1.0.0"}),
            patch.object(about_module, "fetch_latest_release", side_effect=_timeout_error()),
        ):
            result = about_module._check_for_updates_blocking(force=True)
            self.assertEqual(result["error"], "Connection timeout")
            self.assertIs(about_module._update_check_cache, result)

    def test_forced_checks_are_limited_to_one_request_per_minute(self) -> None:
        import app.services.about as about_module

        with (
            patch.object(about_module, "_update_check_cache", None),
            patch.object(about_module, "_update_check_time", 0.0),
            patch.object(about_module, "get_build_info", return_value={"version": "1.0.0"}),
            patch.object(about_module, "time") as clock,
            patch.object(about_module, "fetch_latest_release", side_effect=_timeout_error()) as fetch,
        ):
            for now, expected_requests in ((1000.0, 1), (1059.0, 1), (1060.0, 2)):
                clock.monotonic.return_value = now
                about_module._check_for_updates_blocking(force=True)
                self.assertEqual(fetch.call_count, expected_requests, now)

    def test_rate_limit_response_blocks_all_requests_until_it_ends(self) -> None:
        import app.services.about as about_module

        # Without retry_after the fallback is 15 minutes; a longer wait outlasts the result cache.
        for status, retry_after, seconds in ((403, None, 900), (429, None, 900), (403, 120.0, 120), (429, 3600.0, 3600)):
            good = {
                "update_available": False,
                "current_version": "1.0.0",
                "latest_version": "1.0.0",
                "release_url": None,
                "published_at": None,
                "error": None,
            }
            error = ReleaseHttpStatusError(status, retry_after=retry_after)
            with (
                self.subTest(status=status, retry_after=retry_after),
                patch.object(about_module, "_update_check_cache", good),
                patch.object(about_module, "_update_check_time", 0.0),
                patch.object(about_module, "_update_check_force_after", 0.0),
                patch.object(about_module, "_update_check_blocked_until", 0.0),
                patch.object(about_module, "get_build_info", return_value={"version": "1.0.0"}),
                patch.object(about_module, "time") as clock,
                patch.object(about_module, "fetch_latest_release", side_effect=error) as fetch,
            ):
                clock.monotonic.return_value = 5000.0
                self.assertIs(about_module._check_for_updates_blocking(force=True), good)
                clock.monotonic.return_value = 4999.0 + seconds
                self.assertIs(about_module._check_for_updates_blocking(force=True), good)
                self.assertIs(about_module._check_for_updates_blocking(force=False), good)
                self.assertEqual(fetch.call_count, 1)
                clock.monotonic.return_value = 5000.0 + seconds
                about_module._check_for_updates_blocking(force=True)
                self.assertEqual(fetch.call_count, 2)


class UIAboutTests(unittest.TestCase):
    def setUp(self) -> None:
        _ENV.apply()
        self.onboarding_patcher = patch(
            "app.routers.ui._common.get_onboarding_state",
            new=AsyncMock(return_value=SimpleNamespace(status="completed")),
        )
        self.onboarding_patcher.start()

    def tearDown(self) -> None:
        self.onboarding_patcher.stop()
        get_settings.cache_clear()

    @staticmethod
    async def _session_override():
        yield AsyncMock()

    def _build_app(self):
        return build_ui_test_app(
            about_router,
            session_override=self._session_override,
            stub_routes=[
                ("GET", "/", "home_page"),
                ("GET", "/sites", "sites_page"),
                ("GET", "/caddyfile", "caddyfile_page"),
                ("POST", "/logout", "logout_action"),
            ],
        )

    def test_about_page_renders_sections(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        with (
            patch("app.routers.ui.about.require_user", new=AsyncMock(return_value=current_user)),
            TestClient(app) as client,
        ):
            response = client.get("/about")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Application Details", response.text)
        self.assertIn("Check for Updates", response.text)
        self.assertIn("Dependencies", response.text)
        self.assertIn("Changelog", response.text)
        self.assertIn('href="https://gill-bates.github.io/caddybuddy/"', response.text)
        # A known dependency and the update-check widget should be present.
        self.assertIn("fastapi", response.text)
        self.assertIn('id="btn-check-updates"', response.text)

    def test_about_page_redirects_when_anonymous(self) -> None:
        app = self._build_app()
        with (
            patch("app.routers.ui.about.require_user", new=AsyncMock(return_value=None)),
            TestClient(app) as client,
        ):
            response = client.get("/about", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/login")

    def test_check_updates_returns_json(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        payload = {
            "update_available": True,
            "current_version": "1.5",
            "latest_version": "1.6",
            "release_url": "https://github.com/Gill-Bates/caddybuddy/releases/tag/v1.6",
            "published_at": "2026-07-01T00:00:00Z",
            "error": None,
        }
        with (
            patch("app.routers.ui.about.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.about.check_for_updates", new=AsyncMock(return_value=payload)) as mock_check,
            TestClient(app) as client,
        ):
            response = client.get("/about/check-updates?force=true")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), payload)
        # Admin may force a live check.
        mock_check.assert_awaited_once_with(True)

    def test_check_updates_force_restricted_to_admin(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="bob", role="user")
        with (
            patch("app.routers.ui.about.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.about.check_for_updates", new=AsyncMock(return_value={})) as mock_check,
            TestClient(app) as client,
        ):
            response = client.get("/about/check-updates?force=true")

        self.assertEqual(response.status_code, 200)
        # Non-admin force requests are downgraded to a cached check.
        mock_check.assert_awaited_once_with(False)

    def test_check_updates_requires_authentication(self) -> None:
        app = self._build_app()
        with (
            patch("app.routers.ui.about.require_user", new=AsyncMock(return_value=None)),
            TestClient(app) as client,
        ):
            response = client.get("/about/check-updates")
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
