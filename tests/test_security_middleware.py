#!/usr/bin/env python3
#
# tests/test_security_middleware.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import os
import re
import unittest
from base64 import b64encode
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import itsdangerous
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from app.config.settings import get_settings
from app.middleware.session import RequestAwareSessionMiddleware
from tests.env_overrides import TEST_ENV


class _SecurityTestEnvMixin:
    def setUp(self) -> None:
        self._env_patch = patch.dict(os.environ, TEST_ENV, clear=False)
        self._env_patch.start()
        get_settings.cache_clear()
        from app.dependencies.web import ensure_csrf_token
        from app.middleware import csrf as csrf_module

        self._ensure_csrf_token = ensure_csrf_token
        self._csrf_module = csrf_module
        self._csrf_module._auth_cookie_names.cache_clear()

    def tearDown(self) -> None:
        self._env_patch.stop()
        get_settings.cache_clear()
        self._csrf_module._auth_cookie_names.cache_clear()


class SecurityHeadersMiddlewareTests(_SecurityTestEnvMixin, unittest.TestCase):
    def test_security_headers_are_added_to_http_responses(self) -> None:
        app = FastAPI()
        app.add_middleware(self._csrf_module.SecurityHeadersMiddleware)

        @app.get("/")
        async def index() -> dict[str, str]:
            return {"status": "ok"}

        with TestClient(app) as client:
            response = client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("content-security-policy", response.headers)
        self.assertEqual(response.headers["x-frame-options"], "DENY")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(response.headers["referrer-policy"], "strict-origin-when-cross-origin")
        self.assertEqual(
            response.headers["permissions-policy"],
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        self.assertEqual(response.headers["cross-origin-opener-policy"], "same-origin")
        self.assertNotIn("strict-transport-security", response.headers)

    def test_csp_nonce_is_shared_between_request_state_and_header(self) -> None:
        app = FastAPI()
        app.add_middleware(self._csrf_module.CSRFMiddleware)
        app.add_middleware(
            RequestAwareSessionMiddleware,
            secret_key="unit-test-secret-key-for-testing",
        )
        app.add_middleware(self._csrf_module.SecurityHeadersMiddleware)

        @app.get("/")
        async def index(request: Request) -> PlainTextResponse:
            return PlainTextResponse(request.state.csp_nonce)

        with TestClient(app) as client:
            response = client.get("/")

        nonce = response.text
        self.assertRegex(response.headers["content-security-policy"], rf"style-src 'self' 'nonce-{re.escape(nonce)}'")
        self.assertEqual(nonce, response.headers["content-security-policy"].split("'nonce-", 1)[1].split("'", 1)[0])

    def test_hsts_is_added_for_https_requests(self) -> None:
        app = FastAPI()
        app.add_middleware(self._csrf_module.SecurityHeadersMiddleware)

        @app.get("/")
        async def index() -> dict[str, str]:
            return {"status": "ok"}

        with TestClient(app, base_url="https://example.test") as client:
            response = client.get("/")

        self.assertEqual(
            response.headers["strict-transport-security"],
            "max-age=63072000; includeSubDomains",
        )


class CSRFMiddlewareTests(_SecurityTestEnvMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()

    def _build_app(self) -> FastAPI:
        app = FastAPI()
        app.add_middleware(self._csrf_module.CSRFMiddleware)
        app.add_middleware(
            RequestAwareSessionMiddleware,
            secret_key="unit-test-secret-key-for-testing",
        )

        @app.get("/login")
        async def login_page(request: Request) -> PlainTextResponse:
            return PlainTextResponse(self._ensure_csrf_token(request))

        @app.post("/api/protected")
        async def protected() -> PlainTextResponse:
            return PlainTextResponse("ok")

        @app.get("/api/public")
        async def public_api() -> PlainTextResponse:
            return PlainTextResponse("ok")

        return app

    def _settings_patch(self):
        return patch(
            "app.middleware.csrf.get_settings",
            return_value=SimpleNamespace(session_cookie_name="caddybuddy_session"),
        )

    def test_api_request_uses_configured_session_cookie_name_for_csrf_enforcement(self) -> None:
        app = self._build_app()

        with self._settings_patch(), TestClient(app) as client:
            # The GET seeds the session cookie the middleware reads; its CSRF token
            # is deliberately not sent so the POST must be rejected.
            client.get("/login")
            client.cookies.set("caddybuddy_session", client.cookies.get("session") or "session-cookie")
            response = client.post("/api/protected")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "CSRF token missing or invalid"})

    def test_origin_check_rejects_same_host_different_port(self) -> None:
        app = self._build_app()

        with (
            self._settings_patch(),
            TestClient(app, base_url="https://example.test") as client,
        ):
            csrf_token = client.get("/login").text
            client.cookies.set("caddybuddy_session", client.cookies.get("session") or "session-cookie")
            response = client.post(
                "/api/protected",
                headers={
                    "Origin": "https://example.test:444",
                    "X-CSRF-Token": csrf_token,
                },
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "Cross-origin request blocked"})

    def test_bearer_header_does_not_bypass_cookie_authenticated_api_request(self) -> None:
        app = self._build_app()

        with (
            self._settings_patch(),
            TestClient(app) as client,
        ):
            client.get("/login")
            client.cookies.set("caddybuddy_session", client.cookies.get("session") or "session-cookie")
            response = client.post(
                "/api/protected",
                headers={"Authorization": "bearer token-value"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "CSRF token missing or invalid"})

    def test_stateless_bearer_api_request_skips_csrf(self) -> None:
        app = self._build_app()

        with self._settings_patch(), TestClient(app) as client:
            response = client.post(
                "/api/protected",
                headers={"Authorization": "Bearer token-value"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "ok")

    def test_multipart_request_requires_header_without_parsing_form_body(self) -> None:
        app = self._build_app()

        with (
            self._settings_patch(),
            TestClient(app) as client,
        ):
            csrf_token = client.get("/login").text
            client.cookies.set("caddybuddy_session", client.cookies.get("session") or "session-cookie")
            with patch("starlette.requests.Request.form", side_effect=AssertionError("form() should not be called")):
                response = client.post(
                    "/api/protected",
                    files={"csrf_token": (None, csrf_token)},
                )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "CSRF token missing or invalid"})

    def test_oversized_urlencoded_body_is_rejected_before_buffering(self) -> None:
        app = self._build_app()
        oversized = b"csrf_token=x&pad=" + b"a" * (2 * 1024 * 1024)

        with self._settings_patch(), TestClient(app) as client:
            client.get("/login")
            client.cookies.set("caddybuddy_session", client.cookies.get("session") or "session-cookie")
            declared = client.post(
                "/api/protected",
                content=oversized,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            streamed = client.post(
                "/api/protected",
                content=iter([oversized[:1024], oversized[1024:]]),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )

        self.assertEqual(declared.status_code, 413)
        self.assertEqual(streamed.status_code, 413)

    def test_cookie_authenticated_api_request_accepts_valid_csrf_header(self) -> None:
        app = self._build_app()

        with (
            self._settings_patch(),
            TestClient(app) as client,
        ):
            csrf_token = client.get("/login").text
            client.cookies.set("caddybuddy_session", client.cookies.get("session") or "session-cookie")
            response = client.post(
                "/api/protected",
                headers={"X-CSRF-Token": csrf_token},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "ok")

    def test_safe_api_requests_do_not_prime_session_csrf_token(self) -> None:
        app = self._build_app()

        with self._settings_patch(), TestClient(app) as client:
            response = client.get("/api/public")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "ok")
        self.assertNotIn("session=", response.headers.get("set-cookie", "").lower())

    def test_cookie_authenticated_api_request_rejects_invalid_csrf_header(self) -> None:
        app = self._build_app()

        with (
            self._settings_patch(),
            TestClient(app) as client,
        ):
            client.get("/login")
            client.cookies.set("caddybuddy_session", client.cookies.get("session") or "session-cookie")
            response = client.post(
                "/api/protected",
                headers={"X-CSRF-Token": "invalid"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "CSRF token missing or invalid"})

    def test_safe_requests_prime_session_csrf_token(self) -> None:
        app = self._build_app()

        with TestClient(app) as client:
            response = client.get("/login")

        self.assertRegex(response.text, r"^[A-Za-z0-9_-]+\.[0-9a-f]{64}$")
        self.assertTrue(client.cookies.get("session"))

    def test_ui_post_route_requires_csrf_under_variant_a(self) -> None:
        app = FastAPI()
        app.add_middleware(self._csrf_module.CSRFMiddleware)
        app.add_middleware(
            RequestAwareSessionMiddleware,
            secret_key="unit-test-secret-key-for-testing",
        )

        @app.get("/login")
        async def login_page(request: Request) -> PlainTextResponse:
            return PlainTextResponse(self._ensure_csrf_token(request))

        @app.post("/settings/change-password")
        async def change_password() -> PlainTextResponse:
            return PlainTextResponse("ok")

        with TestClient(app) as client:
            client.get("/login")
            response = client.post("/settings/change-password")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "CSRF token missing or invalid"})

    def test_signed_cookie_with_corrupt_payload_yields_empty_session(self) -> None:
        secret = "unit-test-secret-key-for-testing"
        app = FastAPI()
        app.add_middleware(RequestAwareSessionMiddleware, secret_key=secret)

        @app.get("/probe")
        async def probe(request: Request) -> dict[str, int]:
            return {"keys": len(request.session)}

        signer = itsdangerous.TimestampSigner(secret)
        payloads = (b"!!not-base64!!", b64encode(b"[1, 2]"), b64encode(b"{broken"))
        with TestClient(app) as client:
            for payload in payloads:
                client.cookies.set("session", signer.sign(payload).decode("utf-8"))
                response = client.get("/probe")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"keys": 0})

    def test_forwarded_proto_header_alone_does_not_enable_hsts(self) -> None:
        app = FastAPI()
        app.add_middleware(self._csrf_module.SecurityHeadersMiddleware)

        @app.get("/")
        async def index() -> dict[str, str]:
            return {"status": "ok"}

        with TestClient(app) as client:
            response = client.get("/", headers={"X-Forwarded-Proto": "https"})

        self.assertNotIn("strict-transport-security", response.headers)


class TrackedSessionTests(unittest.TestCase):
    def test_pop_marks_modified_only_when_key_existed(self) -> None:
        from app.middleware.session import _TrackedSession

        session = _TrackedSession({"a": 1})
        self.assertIsNone(session.pop("missing", None))
        self.assertFalse(session.modified)
        self.assertEqual(session.pop("a"), 1)
        self.assertTrue(session.modified)


class UserSessionFingerprintTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_for_otp_user_survives_reinitialization_and_rotates_on_otp_change(self) -> None:
        from app.dependencies import web

        user = SimpleNamespace(
            id=7,
            is_active=True,
            password_hash="new-hash",
            otp_secret="encrypted-secret",
            otp_enabled=True,
            mail_pin_enabled=False,
        )
        request = SimpleNamespace(session={})

        with patch.object(web.user_repository, "get_by_id", new=AsyncMock(return_value=user)):
            web.initialize_user_session(request, user)
            self.assertIs(await web.get_session_user(request, SimpleNamespace()), user)

            user.otp_enabled = False
            self.assertIsNone(await web.get_session_user(request, SimpleNamespace()))


if __name__ == "__main__":
    unittest.main()
