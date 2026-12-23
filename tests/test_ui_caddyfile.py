#!/usr/bin/env python3
#
# tests/test_ui_caddyfile.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.config.settings import get_settings
from tests.env_overrides import ModuleEnv

_ENV = ModuleEnv()

from fastapi.testclient import TestClient

from app.routers.ui.caddyfile import router as caddyfile_router
from tests.ui_test_app import build_ui_test_app, extract_csrf_token


def tearDownModule() -> None:
    _ENV.restore()


class UICaddyfileTests(unittest.TestCase):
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

    @staticmethod
    def _session_override_for(session):
        async def _override():
            yield session

        return _override

    def _build_app(self):
        return build_ui_test_app(
            caddyfile_router,
            session_override=self._session_override,
            stub_routes=[
                ("GET", "/", "home_page"),
                ("GET", "/sites", "sites_page"),
                ("POST", "/logout", "logout_action"),
            ],
        )

    def _build_app_with_session(self, session):
        return build_ui_test_app(
            caddyfile_router,
            session_override=self._session_override_for(session),
            stub_routes=[
                ("GET", "/", "home_page"),
                ("GET", "/sites", "sites_page"),
                ("POST", "/logout", "logout_action"),
            ],
        )

    def _assert_response_has_csp_nonce(self, response) -> None:
        header = response.headers["content-security-policy"]
        match = re.search(r"style-src 'self' 'nonce-([^']+)'", header)
        if not match:
            raise AssertionError(f"CSP nonce missing from header: {header}")
        nonce = match.group(1)
        self.assertIn(f'<meta name="csp-nonce" content="{nonce}">', response.text)

    def test_caddyfile_desktop_css_keeps_card_shadow_inside_safe_gutter(self) -> None:
        css_path = Path(__file__).resolve().parents[1] / "app/static/css/app.css"
        css = css_path.read_text(encoding="utf-8")

        column_rule = re.search(r"\.app-page--caddyfile>\.app-grid>\.col-12 \{([^}]*)\}", css)
        self.assertIsNotNone(column_rule, "Desktop Caddyfile column rule .app-page--caddyfile>.app-grid>.col-12 not found.")
        column_block = column_rule.group(1)
        for declaration in ("overflow: visible;", "padding-inline: 0.35rem;", "margin-inline: -0.35rem;"):
            self.assertIn(
                declaration,
                column_block,
                "Desktop Caddyfile column must keep a small horizontal gutter so the panel shadow is not clipped.",
            )
        self.assertIn(
            "body:has(.app-page--caddyfile) .app-container {\n        display: flex;\n        flex-direction: column;\n        flex: 1 1 0;\n        min-height: 0;\n        height: 100%;\n        overflow: visible;\n    }",
            css,
            "Desktop Caddyfile container must not clip the panel shadow.",
        )
        self.assertIn(
            ".app-page--caddyfile .caddyfile-editor-panel {\n        display: flex;\n        flex-direction: column;\n        width: 100%;\n        flex: 1 1 auto;\n        min-height: 30rem;\n        height: auto;\n        overflow: hidden;\n        align-self: stretch;\n    }",
            css,
            "Desktop Caddyfile panel must match the stable full-height card layout used on other pages.",
        )

    def test_code_editor_follows_programmatic_textarea_writes(self) -> None:
        # Validate writes the formatted text into the textarea and dispatches "input".
        root = Path(__file__).resolve().parents[1]
        source = (root / "app/static/js/caddy-editor.js").read_text(encoding="utf-8")
        self.assertIn('textarea.addEventListener("input", handleTextareaInput)', source)
        self.assertIn('textarea.removeEventListener("input", handleTextareaInput)', source)
        bundle = (root / "app/static/vendor/codemirror/caddybuddy-codemirror.js").read_text(encoding="utf-8")
        self.assertRegex(bundle, r'addEventListener\("input",\w+\)')

    def test_code_editor_bundle_ships_third_party_notices(self) -> None:
        # The bundle is built with --legal-comments=none, so the notices file carries the licences.
        root = Path(__file__).resolve().parents[1]
        lock = json.loads(
            (root / "tools/codemirror/package-lock.json").read_text(encoding="utf-8")
        )
        notices = (root / "app/static/vendor/codemirror/LICENSE").read_text(
            encoding="utf-8"
        )
        locked = [
            f"{path.removeprefix('node_modules/')} {meta['version']}"
            for path, meta in lock["packages"].items()
            if path and not meta.get("dev") and "esbuild" not in path
        ]
        self.assertTrue(locked)
        for heading in locked:
            self.assertIn(f"\n{heading}\n", notices)
        self.assertEqual(notices.count("Permission is hereby granted"), len(locked))

    def test_code_editors_use_16px_text_on_touch_devices(self) -> None:
        # iOS Safari zooms into a focused field below 16px; CodeMirror's own theme sets 0.9rem.
        css = (Path(__file__).resolve().parents[1] / "app/static/css/app.css").read_text(encoding="utf-8")
        touch_rule = re.search(
            r"@media \(hover: none\) and \(pointer: coarse\) \{\n\n    \.form-control,.*?\n\}\n",
            css,
            re.DOTALL,
        )
        self.assertIsNotNone(touch_rule, "Touch-device media query that lifts inputs to 1rem not found.")

        self.assertIn(
            "    .caddyfile-editor-panel .cm-editor,\n    .sites-form-panel__config .cm-editor {\n        font-size: 1rem;\n    }",
            touch_rule.group(0),
            "Code editors must render 16px text on touch devices so iOS Safari does not zoom on focus.",
        )

    def test_caddyfile_mobile_css_keeps_horizontal_editor_scroll(self) -> None:
        css_path = Path(__file__).resolve().parents[1] / "app/static/css/app.css"
        css = css_path.read_text(encoding="utf-8")

        self.assertIn(
            "@media (max-width: 767.98px) {\n\n    .caddyfile-editor-panel__textarea,\n    #site-caddy-directives {\n        white-space: pre;\n        overflow-wrap: normal;\n        overflow-x: auto;\n        min-height: 18rem;\n    }\n\n    .caddyfile-editor-panel .cm-scroller,\n    .sites-form-panel__config .cm-scroller {\n        width: 100%;\n        min-width: 0;\n        overflow-x: auto;\n        overflow-y: auto;\n    }\n\n    .caddyfile-editor-panel .cm-content,\n    .sites-form-panel__config .cm-content {\n        min-width: 0;\n    }\n\n    .caddyfile-editor-panel__actions {\n        min-width: 0;\n    }\n}",
            css,
            "Mobile code editors must keep horizontal swipe/scroll instead of forcing wrapped lines.",
        )
        self.assertIn(
            "@media (max-width: 767.98px) {\n    .app-main {\n        padding-top: calc(var(--cb-mobile-topbar-height) + 0.75rem);\n    }",
            css,
            "Mobile pages must keep balanced spacing below the fixed top bar.",
        )

    def test_caddyfile_page_disables_validate_button_when_empty(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        runtime_status = SimpleNamespace(
            onboarding_required=False,
            caddyfile_path="/app/Caddyfile",
            admin_api_reachable=True,
        )

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.get_baseline_caddyfile", new=AsyncMock(return_value="")),
            patch("app.routers.ui.caddyfile.get_caddy_runtime_status", new=AsyncMock(return_value=runtime_status)),
            TestClient(app) as client,
        ):
            response = client.get("/caddyfile")

        self.assertEqual(response.status_code, 200)
        self.assertIn('class="app-page app-page--caddyfile"', response.text)
        self.assertIn('class="panel-card caddyfile-editor-panel"', response.text)
        self.assertIn('class="caddyfile-editor-panel__form"', response.text)
        self.assertIn('class="form-control font-monospace caddyfile-editor-panel__textarea"', response.text)
        self.assertIn("/static/vendor/codemirror/caddybuddy-codemirror.js", response.text)
        self.assertIn("data-caddyfile-config-form", response.text)
        self.assertIn('id="caddyfile-validate-btn"', response.text)
        self.assertIn('data-validate-error-prefix="Caddyfile invalid"', response.text)
        self.assertRegex(
            response.text,
            r'id="caddyfile-validate-btn"[^>]*disabled[^>]*aria-disabled="true"',
        )
        self._assert_response_has_csp_nonce(response)
        self.assertIn('build ', response.text)

    def test_caddyfile_page_buttons_start_disabled_until_changes(self) -> None:
        """Buttons start disabled; JavaScript enables them when changes are made."""
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        runtime_status = SimpleNamespace(
            onboarding_required=False,
            caddyfile_path="/app/Caddyfile",
            admin_api_reachable=True,
        )

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch(
                "app.routers.ui.caddyfile.get_baseline_caddyfile",
                new=AsyncMock(return_value="{")
            ),
            patch("app.routers.ui.caddyfile.get_caddy_runtime_status", new=AsyncMock(return_value=runtime_status)),
            TestClient(app) as client,
        ):
            response = client.get("/caddyfile")

        self.assertEqual(response.status_code, 200)
        self.assertIn('class="app-page app-page--caddyfile"', response.text)
        self.assertIn('class="panel-card caddyfile-editor-panel"', response.text)
        self.assertIn('id="caddyfile-validate-btn"', response.text)
        self.assertIn('id="caddyfile-save-btn"', response.text)
        # Buttons start disabled in HTML; JavaScript enables them on change
        self.assertRegex(
            response.text,
            r'id="caddyfile-validate-btn"[^>]*disabled[^>]*aria-disabled="true"',
        )
        self.assertRegex(
            response.text,
            r'id="caddyfile-save-btn"[^>]*disabled[^>]*aria-disabled="true"',
        )
        self._assert_response_has_csp_nonce(response)
        self.assertIn('build ', response.text)

    def test_caddyfile_page_shows_configured_mounted_path_in_onboarding_notice(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        runtime_status = SimpleNamespace(
            onboarding_required=True,
            caddyfile_path="/custom/mounted/Caddyfile",
            admin_api_reachable=True,
        )

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.get_baseline_caddyfile", new=AsyncMock(return_value="")),
            patch("app.routers.ui.caddyfile.get_caddy_runtime_status", new=AsyncMock(return_value=runtime_status)),
            TestClient(app) as client,
        ):
            response = client.get("/caddyfile")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Mounted Caddyfile Path", response.text)
        self.assertIn("/custom/mounted/Caddyfile", response.text)

    def test_caddyfile_page_falls_back_to_configured_default_baseline(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="admin", role="admin")
        runtime_status = SimpleNamespace(
            onboarding_required=False,
            caddyfile_path="/app/Caddyfile",
            admin_api_reachable=True,
        )
        configured_default = "{\n    email ops@example.com\n}"

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.get_baseline_caddyfile", new=AsyncMock(return_value="")),
            patch("app.routers.ui.caddyfile.get_caddy_runtime_status", new=AsyncMock(return_value=runtime_status)),
            patch(
                "app.routers.ui.caddyfile.get_settings",
                return_value=SimpleNamespace(caddy_baseline_caddyfile=configured_default),
            ),
            TestClient(app) as client,
        ):
            response = client.get("/caddyfile")

        self.assertEqual(response.status_code, 200)
        self.assertIn("email ops@example.com", response.text)

    def test_caddyfile_page_redirects_non_admin_user(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="operator", role="user")

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            TestClient(app) as client,
        ):
            response = client.get("/caddyfile", follow_redirects=False)

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/")

    def test_validate_caddyfile_rejects_non_admin_user(self) -> None:
        app = self._build_app()
        current_user = SimpleNamespace(username="operator", role="user")

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.validated_csrf_form", new=AsyncMock(return_value={"caddyfile": "example.com { respond \"ok\" }"})),
            patch("app.middleware.csrf.validate_csrf_token"),
            TestClient(app) as client,
        ):
            response = client.post("/caddyfile/validate")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"valid": False, "message": "Administrator access is required."})

    def test_run_onboarding_commits_and_publishes_event_on_success(self) -> None:
        session = AsyncMock()
        app = self._build_app_with_session(session)
        current_user = SimpleNamespace(username="admin", role="admin")
        result = SimpleNamespace(status="onboarded", error=None)
        runtime_status = SimpleNamespace(
            onboarding_required=True,
            caddyfile_path="/app/Caddyfile",
            admin_api_reachable=True,
        )

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.require_admin", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.get_baseline_caddyfile", new=AsyncMock(return_value="")),
            patch("app.routers.ui.caddyfile.get_caddy_runtime_status", new=AsyncMock(return_value=runtime_status)),
            patch("app.routers.ui.caddyfile.onboard_caddy", new=AsyncMock(return_value=result)),
            patch("app.routers.ui.caddyfile.publish_resource_event", new=AsyncMock()) as publish_event,
            TestClient(app) as client,
        ):
            page = client.get("/caddyfile")
            csrf_token = extract_csrf_token(page.text)
            response = client.post(
                "/caddyfile/onboard",
                data={"csrf_token": csrf_token},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/caddyfile")
        session.commit.assert_awaited_once()
        session.rollback.assert_not_called()
        publish_event.assert_awaited_once_with("caddyfile", "onboarded", "primary")

    def test_run_onboarding_commits_without_event_when_already_managed(self) -> None:
        session = AsyncMock()
        app = self._build_app_with_session(session)
        current_user = SimpleNamespace(username="admin", role="admin")
        result = SimpleNamespace(status="already_managed", error=None)
        runtime_status = SimpleNamespace(
            onboarding_required=True,
            caddyfile_path="/app/Caddyfile",
            admin_api_reachable=True,
        )

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.require_admin", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.get_baseline_caddyfile", new=AsyncMock(return_value="")),
            patch("app.routers.ui.caddyfile.get_caddy_runtime_status", new=AsyncMock(return_value=runtime_status)),
            patch("app.routers.ui.caddyfile.onboard_caddy", new=AsyncMock(return_value=result)),
            patch("app.routers.ui.caddyfile.publish_resource_event", new=AsyncMock()) as publish_event,
            TestClient(app) as client,
        ):
            page = client.get("/caddyfile")
            csrf_token = extract_csrf_token(page.text)
            response = client.post(
                "/caddyfile/onboard",
                data={"csrf_token": csrf_token},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/caddyfile")
        session.commit.assert_awaited_once()
        session.rollback.assert_not_called()
        publish_event.assert_not_called()

    def test_run_onboarding_rolls_back_without_event_on_failure(self) -> None:
        session = AsyncMock()
        app = self._build_app_with_session(session)
        current_user = SimpleNamespace(username="admin", role="admin")
        result = SimpleNamespace(status="error", error="boom")
        runtime_status = SimpleNamespace(
            onboarding_required=True,
            caddyfile_path="/app/Caddyfile",
            admin_api_reachable=True,
        )

        with (
            patch("app.routers.ui.caddyfile.require_user", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.require_admin", new=AsyncMock(return_value=current_user)),
            patch("app.routers.ui.caddyfile.get_baseline_caddyfile", new=AsyncMock(return_value="")),
            patch("app.routers.ui.caddyfile.get_caddy_runtime_status", new=AsyncMock(return_value=runtime_status)),
            patch("app.routers.ui.caddyfile.onboard_caddy", new=AsyncMock(return_value=result)),
            patch("app.routers.ui.caddyfile.publish_resource_event", new=AsyncMock()) as publish_event,
            TestClient(app) as client,
        ):
            page = client.get("/caddyfile")
            csrf_token = extract_csrf_token(page.text)
            response = client.post(
                "/caddyfile/onboard",
                data={"csrf_token": csrf_token},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/caddyfile")
        session.rollback.assert_awaited_once()
        session.commit.assert_not_called()
        publish_event.assert_not_called()


if __name__ == "__main__":
    unittest.main()
