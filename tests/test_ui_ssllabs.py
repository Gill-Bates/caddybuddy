#!/usr/bin/env python3
#
# tests/test_ui_ssllabs.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import asyncio
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.config.settings import get_settings
from tests.env_overrides import ModuleEnv

_ENV = ModuleEnv()

from fastapi.testclient import TestClient

from app.dependencies.web import redirect_to
from app.routers.ui.ssllabs import router as ssllabs_router
from app.services.ssllabs import SslLabsScheduleUpdateResult
from tests.ui_test_app import build_ui_test_app, extract_csrf_token


def tearDownModule() -> None:
    _ENV.restore()


class UISslLabsTests(unittest.TestCase):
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
            ssllabs_router,
            session_override=self._session_override,
            stub_routes=[
                ("GET", "/", "home_page"),
                ("GET", "/caddyfile", "caddyfile_page"),
                ("GET", "/sites", "sites_page"),
                ("POST", "/logout", "logout_action"),
            ],
        )

    def test_ssllabs_page_empty_state_links_to_sites_page(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        with (
            patch("app.routers.ui.ssllabs.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.ssllabs.ssllabs_service.sync_targets", new=AsyncMock()),
            patch(
                "app.routers.ui.ssllabs.ssllabs_repository.list_targets_with_latest_scans",
                new=AsyncMock(return_value=[]),
            ),
            TestClient(app) as client,
        ):
            response = client.get("/ssl-labs")

        self.assertEqual(response.status_code, 200)
        self.assertIn('<a href="/sites">Create a site</a> first.', response.text)

    def test_ssllabs_page_renders_rows_and_external_notice(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        target = SimpleNamespace(
            id=1,
            host="example.com",
            schedule_frequency="weekly",
            next_scheduled_at=datetime(2026, 5, 28, 12, 0, tzinfo=UTC),
        )
        second_target = SimpleNamespace(
            id=2,
            host="www.example.com",
            schedule_frequency="weekly",
            next_scheduled_at=datetime(2026, 6, 27, 12, 0, tzinfo=UTC),
        )
        site = SimpleNamespace(id=1, site_name="Marketing", domain="example.com, www.example.com", enabled=True)
        scan = SimpleNamespace(
            grade="A+",
            status="ready",
            completed_at=datetime.now(UTC) - timedelta(hours=1),
            started_at=datetime.now(UTC) - timedelta(hours=2),
            endpoint_count=2,
            error_message=None,
            result_json={
                "endpoints": [
                    {"ipAddress": "203.0.113.10", "grade": "A+", "statusMessage": "Ready"},
                    {"ipAddress": "2001:db8::10", "grade": "A+", "statusMessage": "Ready"},
                ]
            },
        )

        with (
            patch("app.routers.ui.ssllabs.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.ssllabs.ssllabs_service.sync_targets", new=AsyncMock()),
            patch(
                "app.routers.ui.ssllabs.ssllabs_repository.list_targets_with_latest_scans",
                new=AsyncMock(return_value=[(target, site, scan), (second_target, site, None)]),
            ),
            TestClient(app) as client,
        ):
            response = client.get("/ssl-labs")

        self.assertEqual(response.status_code, 200)
        self.assertIn("SSL Labs", response.text)
        self.assertIn("Marketing", response.text)
        self.assertIn("example.com", response.text)
        self.assertIn("www.example.com", response.text)
        self.assertIn('data-ssllabs-filter-root', response.text)
        self.assertIn('data-ssllabs-search', response.text)
        self.assertIn('data-ssllabs-grade-filter', response.text)
        self.assertIn('data-ssllabs-visible-count', response.text)
        self.assertIn('data-ssllabs-visible-label', response.text)
        self.assertIn('aria-live="polite"', response.text)
        self.assertIn("Domains found", response.text)
        self.assertIn("Schedule", response.text)
        self.assertIn("Actions", response.text)
        self.assertIn('data-ssllabs-filter-preset="all"', response.text)
        self.assertIn('data-ssllabs-filter-preset="issues"', response.text)
        self.assertIn('data-ssllabs-filter-preset="not-scanned"', response.text)
        self.assertIn('class="app-page ssllabs-page"', response.text)
        self.assertIn('class="ssllabs-scrollbox"', response.text)
        self.assertIn('data-ssllabs-site-row', response.text)
        self.assertIn('data-ssllabs-filter-card', response.text)
        self.assertIn('data-ssllabs-grade="a+"', response.text)
        self.assertIn('/static/js/ssllabs-filter.js', response.text)
        self.assertIn('No domains match the current filter.', response.text)
        self.assertIn('class="site-row-title"', response.text)
        self.assertIn('class="status-dot site-status-dot status-dot--online"', response.text)
        self.assertNotIn('class="ssllabs-site-domains mt-2"', response.text)
        self.assertNotIn('class="badge bg-secondary bg-opacity-25 text-body-secondary ssllabs-site-domain-badge">example.com</span>', response.text)
        self.assertNotIn('class="badge bg-secondary bg-opacity-25 text-body-secondary ssllabs-site-domain-badge">www.example.com</span>', response.text)
        self.assertIn("A+", response.text)
        self.assertIn("Weekly", response.text)
        self.assertIn("Monthly", response.text)
        self.assertNotIn('<span class="visually-hidden">Open report</span>', response.text)
        self.assertRegex(response.text, r'<a[^>]*aria-label="Open the latest SSL Labs report for example\.com"')
        self.assertRegex(response.text, r'<button[^>]*aria-label="Start a new SSL Labs scan for example\.com"')
        report_link_index = response.text.index('aria-label="Open the latest SSL Labs report for example.com"')
        scan_button_index = response.text.index('aria-label="Start a new SSL Labs scan for example.com"')
        self.assertLess(report_link_index, scan_button_index)
        self.assertIn('aria-label="No SSL Labs report available yet for www.example.com"', response.text)
        self.assertRegex(
            response.text,
            r'<button[^>]*aria-label="No SSL Labs report available yet for www\.example\.com"[^>]*disabled[^>]*>',
        )
        self.assertNotIn("View report", response.text)
        self.assertNotIn("Check SSL Labs", response.text)
        self.assertIn("Start SSL Labs checks here", response.text)
        self.assertIn('class="table table--management table-hover align-middle mb-0 ssllabs-table"', response.text)
        self.assertIn('class="ssllabs-table__site-col"', response.text)
        self.assertIn('class="ssllabs-table__domain-col"', response.text)
        self.assertIn('class="ssllabs-table__result-col"', response.text)
        self.assertIn('class="ssllabs-table__scheduler-col"', response.text)
        self.assertIn('class="ssllabs-table__actions-col"', response.text)
        self.assertIn('class="table-responsive ssllabs-table-wrap"', response.text)
        self.assertIn('data-label="Site"', response.text)
        self.assertIn('data-label="Domain"', response.text)
        self.assertIn('data-label="Rating"', response.text)
        self.assertIn('<th scope="col">Rating</th>', response.text)
        self.assertIn("Schedule / next run", response.text)
        self.assertIn('enterkeyhint="search"', response.text)
        self.assertIn('Caddy site enabled', response.text)
        self.assertIn('data-label="Schedule"', response.text)
        self.assertIn('data-label="Actions"', response.text)
        self.assertIn('<div class="ssllabs-domain-card"', response.text)
        self.assertNotIn('<details class="ssllabs-domain-card"', response.text)
        self.assertNotIn('class="ssllabs-domain-card__summary"', response.text)
        self.assertNotIn('class="ssllabs-domain-card__actions"', response.text)
        self.assertIn('class="ssllabs-domain-card__quick-actions"', response.text)
        self.assertIn('class="ssllabs-site-cell"', response.text)
        self.assertNotIn('class="cell-actions ssllabs-actions"', response.text)
        self.assertIn("data-require-csrf", response.text)
        self.assertIn("data-loading-submit-button", response.text)
        self.assertNotIn(">Save</button>", response.text)
        self.assertIn("data-ssllabs-autosave", response.text)
        self.assertIn('class="ssllabs-schedule-form__controls"', response.text)
        self.assertIn('class="ssllabs-schedule-form__next-run font-monospace text-nowrap"', response.text)
        self.assertIn('aria-describedby="ssllabs-schedule-next-run-1"', response.text)
        self.assertIn('datetime="2026-05-28T12:00:00+00:00"', response.text)
        self.assertNotIn('<option disabled data-ui-lint-dynamic>Next run', response.text)
        self.assertIn('class="badge bg-success ssllabs-result__grade"', response.text)
        self.assertNotIn('ssllabs-result__status-badge--compact', response.text)
        self.assertNotIn('>Ready</span>', response.text)
        # Row actions stay in the ui-lint click-target audit (32px desktop / 44px touch).
        self.assertNotRegex(response.text, r'btn--icon-only[^>]*data-ui-lint-ignore-click-target')
        self.assertIn('data-ui-lint-dynamic', response.text)
        self.assertIn('class="ssllabs-result__endpoints"', response.text)
        self.assertIn("IPv4", response.text)
        self.assertIn("IPv6", response.text)
        self.assertIn('class="ssllabs-endpoint-chip__check"', response.text)
        self.assertNotIn('ssllabs-endpoint-chip__grade', response.text)
        self.assertIn('ssllabs-result__status-badge--not-scanned">Not scanned</span>', response.text)
        self.assertIn('ssllabs-scan-action js-confirm', response.text)

    def test_ssllabs_mobile_layout_uses_result_schedule_and_actions_grid(self) -> None:
        css_path = Path(__file__).resolve().parents[1] / "app/static/css/app.css"
        css = css_path.read_text(encoding="utf-8")

        self.assertIn(
            ".ssllabs-table tr[data-ssllabs-site-row] {\n        display: grid;\n        grid-template-columns: minmax(0, 1fr) auto;",
            css,
        )
        self.assertIn(
            '.ssllabs-table td[data-label="Domain"],\n    .ssllabs-table td[data-label="Rating"] {\n        grid-column: 1 / -1;',
            css,
        )
        self.assertIn(
            '.ssllabs-table td[data-label="Schedule"] {\n        grid-column: 1 / -1;',
            css,
        )
        self.assertIn(
            '.ssllabs-table td[data-label="Actions"] {\n        grid-column: 1 / -1;\n        justify-self: end;',
            css,
        )
        self.assertNotIn(
            '.ssllabs-table td[data-label="Domains"]::before',
            css,
        )

    def test_ssllabs_page_marks_mixed_filter_grade_for_mixed_endpoints(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        target = SimpleNamespace(
            id=1,
            host="mixed.example.com",
            schedule_frequency=None,
            next_scheduled_at=None,
        )
        site = SimpleNamespace(id=1, site_name="Mixed", domain="mixed.example.com", enabled=True)
        scan = SimpleNamespace(
            grade=None,
            status="ready",
            completed_at=datetime.now(UTC),
            started_at=datetime.now(UTC) - timedelta(hours=1),
            endpoint_count=2,
            error_message=None,
            result_json={
                "endpoints": [
                    {"ipAddress": "203.0.113.10", "grade": "A+", "statusMessage": "Ready"},
                    {"ipAddress": "2001:db8::10", "grade": "B", "statusMessage": "Ready"},
                ]
            },
        )

        with (
            patch("app.routers.ui.ssllabs.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.ssllabs.ssllabs_service.sync_targets", new=AsyncMock()),
            patch(
                "app.routers.ui.ssllabs.ssllabs_repository.list_targets_with_latest_scans",
                new=AsyncMock(return_value=[(target, site, scan)]),
            ),
            TestClient(app) as client,
        ):
            response = client.get("/ssl-labs")

        self.assertEqual(response.status_code, 200)
        self.assertIn('data-ssllabs-grade="mixed"', response.text)

    def test_ssllabs_page_disables_actions_for_non_public_host(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        target = SimpleNamespace(
            id=1,
            host="service.internal",
            schedule_frequency=None,
            next_scheduled_at=None,
        )
        site = SimpleNamespace(id=1, site_name="Internal", domain="service.internal", enabled=True)

        with (
            patch("app.routers.ui.ssllabs.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.ssllabs.ssllabs_service.sync_targets", new=AsyncMock()),
            patch(
                "app.routers.ui.ssllabs.ssllabs_repository.list_targets_with_latest_scans",
                new=AsyncMock(return_value=[(target, site, None)]),
            ),
            TestClient(app) as client,
        ):
            response = client.get("/ssl-labs")

        self.assertEqual(response.status_code, 200)
        self.assertIn('aria-label="No SSL Labs report available yet for service.internal"', response.text)
        self.assertNotRegex(response.text, r'<a[^>]*aria-label="Open the latest SSL Labs report for service\.internal"')
        self.assertIn("public hostname", response.text)
        self.assertRegex(
            response.text,
            r'<button[^>]*aria-label="No SSL Labs report available yet for service\.internal"[^>]*disabled[^>]*>',
        )
        self.assertRegex(response.text, r'name="schedule_frequency"[^>]*disabled')
        self.assertRegex(response.text, r'<input type="hidden" name="mode" value="fresh">')
        self.assertNotRegex(response.text, r'<button[^>]*name="mode"')
        self.assertNotIn("Open last report", response.text)

    def _post_schedule_enable(self, update_result: SslLabsScheduleUpdateResult):
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        target = SimpleNamespace(id=1, host="example.com", schedule_frequency=None, next_scheduled_at=None)
        site = SimpleNamespace(id=1, site_name="Marketing", domain="example.com", enabled=True)

        with (
            patch("app.routers.ui.ssllabs.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.ssllabs.require_admin", new=AsyncMock(return_value=current_user)),
            patch(
                "app.routers.ui.ssllabs.ssllabs_service.update_schedule",
                new=AsyncMock(return_value=update_result),
            ) as update_schedule,
            patch(
                "app.routers.ui.ssllabs.ssllabs_repository.list_targets_with_latest_scans",
                new=AsyncMock(return_value=[(target, site, None)]),
            ),
            TestClient(app) as client,
        ):
            page = client.get("/ssl-labs")
            csrf_token = extract_csrf_token(page.text)
            response = client.post(
                "/ssl-labs/1/schedule",
                data={"csrf_token": csrf_token, "schedule_frequency": "on"},
                follow_redirects=True,
            )

        update_schedule.assert_awaited_once_with(target_id=1, frequency="weekly")
        return response

    def test_schedule_enable_flashes_auto_queued_scan(self) -> None:
        response = self._post_schedule_enable(SslLabsScheduleUpdateResult(auto_scan_queued=True))

        self.assertEqual(response.status_code, 200)
        self.assertIn("Scan automatically queued.", response.text)

    def test_schedule_enable_shows_warning_when_auto_queue_fails(self) -> None:
        response = self._post_schedule_enable(SslLabsScheduleUpdateResult(auto_scan_failed=True))

        self.assertEqual(response.status_code, 200)
        self.assertIn("Schedule was enabled, but the initial scan could not be queued.", response.text)
        self.assertNotIn("Scan automatically queued.", response.text)

    def test_scan_rejects_invalid_mode(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        target = SimpleNamespace(id=1, host="example.com", schedule_frequency=None, next_scheduled_at=None)
        site = SimpleNamespace(id=1, site_name="Marketing", domain="example.com", enabled=True)

        with (
            patch("app.routers.ui.ssllabs.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.ssllabs.require_admin", new=AsyncMock(return_value=current_user)),
            patch(
                "app.routers.ui.ssllabs.ssllabs_repository.list_targets_with_latest_scans",
                new=AsyncMock(return_value=[(target, site, None)]),
            ),
            patch("app.routers.ui.ssllabs.ssllabs_service.request_scan", new=AsyncMock()) as request_scan,
            TestClient(app) as client,
        ):
            page = client.get("/ssl-labs")
            csrf_token = extract_csrf_token(page.text)
            response = client.post(
                "/ssl-labs/1/scan",
                data={"csrf_token": csrf_token, "mode": "frseh"},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Invalid SSL Labs scan mode.", response.text)
        request_scan.assert_not_awaited()

    def test_mutating_routes_redirect_to_onboarding_when_wizard_not_completed(self) -> None:
        current_user = SimpleNamespace(username="admin", role="admin")
        request = SimpleNamespace()
        session = AsyncMock()

        with (
            patch("app.routers.ui.ssllabs.require_admin", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.ssllabs.require_onboarding_completed", new=AsyncMock(return_value=redirect_to("/onboarding"))),
            patch("app.routers.ui.ssllabs.validated_csrf_form", new=AsyncMock(return_value={"csrf_token": "token", "mode": "fresh"})),
            patch("app.routers.ui.ssllabs.ssllabs_service.request_scan", new=AsyncMock()) as request_scan,
        ):
            from app.routers.ui.ssllabs import start_ssllabs_scan

            handler = getattr(start_ssllabs_scan, "__wrapped__", start_ssllabs_scan)
            page = asyncio.run(handler(request=request, target_id=1, session=session))

        self.assertEqual(page.status_code, 303)
        self.assertEqual(page.headers["location"], "/onboarding")
        request_scan.assert_not_awaited()

    def test_filter_grade_prefers_failed_status_over_stale_grade(self) -> None:
        from app.routers.ui.ssllabs import _normalize_filter_grade

        latest_scan = SimpleNamespace(grade="A+", status="failed", error_message="boom")

        self.assertEqual(_normalize_filter_grade(latest_scan, []), "failed")


class ParseScheduleFrequencyTests(unittest.TestCase):
    def test_on_values_map_to_weekly(self) -> None:
        from app.utils.ssllabs import parse_ssllabs_schedule_control

        for value in ("on", "weekly", "true", "1", "yes", "ON", " Weekly "):
            self.assertEqual(parse_ssllabs_schedule_control(value), "weekly")

        self.assertEqual(parse_ssllabs_schedule_control("monthly"), "monthly")

    def test_off_values_map_to_none(self) -> None:
        from app.utils.ssllabs import parse_ssllabs_schedule_control

        for value in ("", "  ", "off", "false", "0", "no"):
            self.assertIsNone(parse_ssllabs_schedule_control(value))

    def test_unknown_value_raises(self) -> None:
        from app.utils.ssllabs import parse_ssllabs_schedule_control

        with self.assertRaises(ValueError):
            parse_ssllabs_schedule_control("yearly")
