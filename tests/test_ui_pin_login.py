#!/usr/bin/env python3
#
# tests/test_ui_pin_login.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Mail PIN sign-in over HTTP: second factor after the password, and passwordless."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import APIRouter

from app.config.limiter import limiter
from app.config.settings import get_settings
from app.utils.hidden_captcha import CaptchaOutcome
from tests.env_overrides import ModuleEnv, clear_auth_key_caches

_ENV = ModuleEnv()

from fastapi.testclient import TestClient

from app.database.session import DbSession, get_db_session
from app.dependencies.web import pending_pin_challenge
from app.repositories.app_settings import app_settings_repository
from app.repositories.mail_pin import mail_pin_repository
from app.repositories.users import user_repository
from app.routers.ui.auth import router as auth_router
from app.routers.ui.pin_login import GENERIC_REQUEST_NOTICE
from app.routers.ui.pin_login import router as pin_router
from app.services.auth import auth_service
from tests.db_support import create_test_session_factory
from tests.mail_support import FAILED, FakeSmtp, LogCapture
from tests.ui_test_app import build_ui_test_app, extract_csrf_token

_PASSWORD = "Password123!"
_INVALID = "Invalid or expired code."
_CSRF_VALUE = re.compile(r'name="csrf_token" value="[^"]+"')
_CAPTCHA_VALUE = re.compile(r'name="captcha_token" value="[^"]+"')
_NONCE_VALUE = re.compile(r'(?:content|nonce)="[A-Za-z0-9_.-]{22,}"')


def tearDownModule() -> None:
    _ENV.restore()
    clear_auth_key_caches()


def _stable(html: str) -> str:
    return _NONCE_VALUE.sub("", _CAPTCHA_VALUE.sub("", _CSRF_VALUE.sub("", html)))


def _wrong_code(code: str) -> str:
    return "000000" if code != "000000" else "111111"


def _session_payload(client: TestClient) -> dict[str, object]:
    cookie = client.cookies.get("session")
    return {} if not cookie else json.loads(base64.b64decode(cookie.split(".")[0]))


class _PinLoginCase(unittest.TestCase):
    password_hash: str

    @classmethod
    def setUpClass(cls) -> None:
        _ENV.apply()
        clear_auth_key_caches()
        cls.password_hash = asyncio.run(auth_service.hash_password(_PASSWORD))

    def setUp(self) -> None:
        _ENV.apply()
        self._temp_dir = tempfile.TemporaryDirectory()
        self.factory = create_test_session_factory(Path(self._temp_dir.name) / "ui.db")
        self.smtp = FakeSmtp()
        patchers = [
            patch(
                "app.routers.ui.auth.verify_captcha_token",
                return_value=CaptchaOutcome.OK,
            ),
            patch(
                "app.routers.ui.pin_login.verify_captcha_token",
                return_value=CaptchaOutcome.OK,
            ),
            patch(
                "app.routers.ui.auth.passkey_service.any_registered", return_value=False
            ),
            self.smtp.patch(),
            patch(
                "app.services.mail_pin.get_session_factory",
                return_value=self.factory,
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self._limiter_enabled = limiter.enabled
        limiter.enabled = False
        self.addCleanup(self._cleanup)
        self.admin_id = self._run(self._seed("second_factor"))

    def _cleanup(self) -> None:
        limiter.enabled = self._limiter_enabled
        self.factory.close()
        self._temp_dir.cleanup()
        get_settings.cache_clear()

    @staticmethod
    def _run(coroutine):
        return asyncio.run(coroutine)

    async def _seed(self, mode: str) -> int:
        async with self.factory() as session:
            admin = await user_repository.create(
                session,
                username="admin",
                email="admin@example.com",
                password_hash=self.password_hash,
                role="admin",
            )
            await user_repository.create(
                session, username="ghost", email=None, password_hash=self.password_hash
            )
            await user_repository.create(
                session,
                username="gone",
                email="gone@example.com",
                password_hash=self.password_hash,
                is_active=False,
            )
            for key, value in {
                "mail_pin_mode": mode,
                "smtp_host": "smtp.example.com",
                "smtp_sender_address": "noreply@example.com",
            }.items():
                await app_settings_repository.set(session, key, value)
            if mode == "second_factor":
                await user_repository.enable_mail_pin(session, admin)
            await session.commit()
            return admin.id

    async def _set_mode(self, mode: str) -> None:
        async with self.factory() as session:
            await app_settings_repository.set(session, "mail_pin_mode", mode)
            await session.commit()

    async def _user_update(self, action) -> None:
        async with self.factory() as session:
            user = await user_repository.get_by_id(session, self.admin_id)
            await action(session, user)
            await session.commit()

    def _client(self) -> TestClient:
        async def _session():
            async with self.factory() as session:
                yield session

        router = APIRouter()
        router.include_router(auth_router)
        router.include_router(pin_router)
        app = build_ui_test_app(
            router,
            session_override=_session,
            stub_routes=[("GET", "/", "home_page")],
        )
        app.dependency_overrides[get_db_session] = _session
        return TestClient(app, follow_redirects=False)

    @staticmethod
    def _token(client: TestClient, path: str) -> str:
        return extract_csrf_token(client.get(path, follow_redirects=True).text)

    def _password_login(
        self, client: TestClient, username: str = "admin", password: str = _PASSWORD
    ):
        page = client.get("/login").text
        return client.post(
            "/login",
            data={
                "username": username,
                "password": password,
                "next": "/",
                "csrf_token": extract_csrf_token(page),
                "captcha_token": "t",
            },
        )

    def _submit_code(self, client: TestClient, code: str):
        return client.post(
            "/login/pin",
            data={"code": code, "csrf_token": self._token(client, "/login/pin")},
        )

    def _request_code(self, client: TestClient, identifier: str):
        token = self._token(client, "/login/pin")
        return client.post(
            "/login/pin/request",
            data={
                "identifier": identifier,
                "next": "/",
                "csrf_token": token,
                "captcha_token": "t",
            },
        )


class SecondFactorLoginTests(_PinLoginCase):
    def test_password_then_code_signs_in_and_no_session_exists_before_the_code(
        self,
    ) -> None:
        with self._client() as client:
            response = self._password_login(client)
            self.assertEqual(
                (response.status_code, response.headers["location"]),
                (303, "/login/pin"),
            )
            pending = _session_payload(client)
            self.assertNotIn("user_id", pending)
            self.assertEqual(pending["pin_pending_kind"], "second_factor")
            self.assertEqual(self.smtp.recipients, ["admin@example.com"])
            self.assertEqual(client.get("/login").headers["location"], "/login/pin")
            page = client.get("/login/pin")
            self.assertEqual(page.status_code, 200)
            self.assertIn('autocomplete="one-time-code"', page.text)
            result = self._submit_code(client, self.smtp.last_code)
            self.assertEqual(
                (result.status_code, result.headers["location"]), (303, "/")
            )
            self.assertEqual(_session_payload(client)["user_id"], self.admin_id)
            self.assertNotIn("pin_pending_kind", _session_payload(client))

    def test_wrong_expired_exhausted_and_replayed_codes_all_fail_with_the_same_page(
        self,
    ) -> None:
        pages = []
        with self._client() as client:
            self._password_login(client)
            code = self.smtp.last_code
            wrong = self._submit_code(client, _wrong_code(code))
            pages.append(wrong)
            for _ in range(4):
                pages.append(self._submit_code(client, _wrong_code(code)))
            pages.append(
                self._submit_code(client, code)
            )  # the sixth attempt: code is dead
            self.assertNotIn("user_id", _session_payload(client))
        with self._client() as client:
            self._password_login(client)

            async def expire():
                async with self.factory() as session:
                    await session.write(
                        lambda c: c.execute(
                            "UPDATE mail_pin_challenges SET expires_at = '2000-01-01T00:00:00+00:00'"
                        )
                    )
                    await session.commit()

            self._run(expire())
            pages.append(self._submit_code(client, self.smtp.last_code))
        with self._client() as client:
            self._password_login(client)
            used = self.smtp.last_code
            self.assertEqual(self._submit_code(client, used).status_code, 303)
        with self._client() as client:
            self._password_login(client)
            self.smtp.messages.pop()  # the replayed value is the one that signed in before
            pages.append(self._submit_code(client, used))
        for page in pages:
            self.assertEqual(page.status_code, 403)
            self.assertIn(_INVALID, page.text)
        self.assertEqual(len({_stable(page.text) for page in pages}), 1)

    def test_a_failed_code_is_logged_without_the_code(self) -> None:
        with self._client() as client, LogCapture() as captured:
            self._password_login(client)
            code = self.smtp.last_code
            attempt = _wrong_code(code)
            self._submit_code(client, attempt)
        failures = [
            line for line in captured.lines if "reason=invalid_mail_pin" in line
        ]
        self.assertEqual(len(failures), 1)
        self.assertIn('username="admin"', failures[0])
        self.assertFalse(
            [line for line in captured.lines if code in line or attempt in line]
        )

    def test_resend_replaces_the_code(self) -> None:
        with self._client() as client:
            self._password_login(client)
            first = self.smtp.last_code
            token = self._token(client, "/login/pin")
            response = client.post("/login/pin/resend", data={"csrf_token": token})
            self.assertEqual(
                (response.status_code, response.headers["location"]),
                (303, "/login/pin"),
            )
            second = self.smtp.last_code
            self.assertEqual(len(self.smtp.messages), 2)
            if first != second:
                self.assertEqual(self._submit_code(client, first).status_code, 403)
                self.assertEqual(self._submit_code(client, second).status_code, 303)

    def test_delivery_failure_shows_a_clean_error_and_creates_no_pending_session(
        self,
    ) -> None:
        smtp = FakeSmtp(FAILED)
        with smtp.patch(), self._client() as client:
            response = self._password_login(client)
            self.assertEqual(response.status_code, 503)
            self.assertIn("We could not send the sign-in code", response.text)
            self.assertNotIn("pin_pending_kind", _session_payload(client))
            self.assertNotIn("user_id", _session_payload(client))
            self.assertNotIn("Connection refused", response.text)

    def test_an_account_without_mail_pin_signs_in_with_the_password_only(self) -> None:
        self._run(
            self._user_update(
                lambda session, user: user_repository.disable_mail_pin(session, user)
            )
        )
        with self._client() as client:
            response = self._password_login(client)
            self.assertEqual(response.headers["location"], "/")
            self.assertEqual(_session_payload(client)["user_id"], self.admin_id)
        self.assertEqual(self.smtp.messages, [])

    def test_totp_accounts_keep_their_authenticator_step(self) -> None:
        async def make_totp(session, user):
            await user_repository.disable_mail_pin(session, user)
            await user_repository.start_otp_enrollment(session, user, "x")
            await user_repository.confirm_otp_enrollment(
                session, user, encrypted_secret="x", recovery_codes="r", counter=1
            )

        self._run(self._user_update(make_totp))
        with self._client() as client:
            self.assertEqual(
                self._password_login(client).headers["location"], "/login/otp"
            )
        self.assertEqual(self.smtp.messages, [])

    def test_a_changed_account_state_invalidates_the_pending_challenge(self) -> None:
        with self._client() as client:
            self._password_login(client)
            code = self.smtp.last_code
            self._run(
                self._user_update(
                    lambda session, user: user_repository.disable_mail_pin(
                        session, user
                    )
                )
            )
            response = self._submit_code(client, code)
            self.assertEqual(response.headers["location"], "/login")
            self.assertNotIn("user_id", _session_payload(client))

    def test_other_modes_do_not_use_the_second_factor(self) -> None:
        for mode in ("off", "login"):
            self._run(self._set_mode(mode))
            with self.subTest(mode=mode), self._client() as client:
                self.assertEqual(self._password_login(client).headers["location"], "/")

    def test_cancel_discards_the_pending_challenge(self) -> None:
        with self._client() as client:
            self._password_login(client)
            token = self._token(client, "/login/pin")
            self.assertEqual(
                client.post("/login/otp/cancel", data={"csrf_token": token}).headers[
                    "location"
                ],
                "/login",
            )
            self.assertEqual(client.get("/login/pin").headers["location"], "/login")


class PasswordlessLoginTests(_PinLoginCase):
    def setUp(self) -> None:
        super().setUp()
        self._run(self._set_mode("login"))
        self._run(
            self._user_update(
                lambda session, user: user_repository.disable_mail_pin(session, user)
            )
        )

    def test_identifier_then_code_signs_in_and_the_cookie_carries_no_account_id(
        self,
    ) -> None:
        with self._client() as client:
            page = client.get("/login/pin")
            self.assertEqual(page.status_code, 200)
            self.assertIn('name="identifier"', page.text)
            response = self._request_code(client, "ADMIN@example.com")
            self.assertEqual(
                (response.status_code, response.headers["location"]),
                (303, "/login/pin"),
            )
            payload = _session_payload(client)
            self.assertEqual(payload["pin_pending_kind"], "login")
            self.assertFalse(
                {"user_id", "pin_pending_user_id", "pin_pending_fingerprint"}
                & set(payload)
            )
            self.assertIn(GENERIC_REQUEST_NOTICE, client.get("/login/pin").text)
            result = self._submit_code(client, self.smtp.last_code)
            self.assertEqual(
                (result.status_code, result.headers["location"]), (303, "/")
            )
            self.assertEqual(_session_payload(client)["user_id"], self.admin_id)

    def test_request_answers_are_identical_for_existing_unknown_inactive_and_emailless_identifiers(
        self,
    ) -> None:
        observed = []
        for identifier in (
            "admin",
            "nobody",
            "gone",
            "ghost",
            "nobody@example.com",
            "gone@example.com",
        ):
            with self._client() as client:
                response = self._request_code(client, identifier)
                payload = _session_payload(client)
                follow_up = client.get("/login/pin")
                observed.append(
                    (
                        response.status_code,
                        response.headers["location"],
                        sorted(
                            response.headers.get_list("set-cookie")
                            and [
                                c.split("=")[0]
                                for c in response.headers.get_list("set-cookie")
                            ]
                        ),
                        response.text,
                        sorted(set(payload) - {"csrf_token"}),
                        follow_up.status_code,
                        _stable(follow_up.text),
                    )
                )
        self.assertEqual(len({entry for entry in map(repr, observed)}), 1)
        self.assertEqual(len(self.smtp.messages), 1)

    def test_code_checks_answer_identically_for_every_kind_of_identifier(self) -> None:
        pages = []
        for identifier in ("admin", "nobody", "gone", "ghost"):
            with self._client() as client:
                self._request_code(client, identifier)
                response = self._submit_code(
                    client,
                    "123456"
                    if identifier != "admin"
                    else _wrong_code(self.smtp.last_code),
                )
                pages.append((response.status_code, _stable(response.text)))
        self.assertEqual(len(set(pages)), 1)
        self.assertEqual(pages[0][0], 403)
        self.assertIn(_INVALID, pages[0][1])

    def test_an_emailless_account_cannot_sign_in_even_with_a_guessed_code(self) -> None:
        with self._client() as client:
            self._request_code(client, "ghost")
            self.assertEqual(self._submit_code(client, "123456").status_code, 403)
            self.assertNotIn("user_id", _session_payload(client))
        self.assertEqual(self.smtp.messages, [])

    def test_a_totp_account_still_needs_its_authenticator_after_the_code(self) -> None:
        async def make_totp(session, user):
            await user_repository.start_otp_enrollment(session, user, "x")
            await user_repository.confirm_otp_enrollment(
                session, user, encrypted_secret="x", recovery_codes="r", counter=1
            )

        self._run(self._user_update(make_totp))
        with self._client() as client:
            self._request_code(client, "admin")
            result = self._submit_code(client, self.smtp.last_code)
            self.assertEqual(result.headers["location"], "/login/otp")
            self.assertNotIn("user_id", _session_payload(client))
            self.assertEqual(
                _session_payload(client)["otp_pending_user_id"], self.admin_id
            )

    def test_resend_for_an_unknown_identifier_looks_like_a_real_resend(self) -> None:
        responses = []
        for identifier in ("admin", "nobody"):
            with self._client() as client:
                self._request_code(client, identifier)
                token = self._token(client, "/login/pin")
                response = client.post("/login/pin/resend", data={"csrf_token": token})
                responses.append(
                    (response.status_code, response.headers["location"], response.text)
                )
        self.assertEqual(responses[0], responses[1])

    def _database_calls(self, action) -> list[str]:
        """Names of every write and commit the session performs while ``action`` runs."""
        calls: list[str] = []
        original_write, original_commit = DbSession.write, DbSession.commit

        async def write(session, function, /, *args, **kwargs):
            calls.append(f"write:{function.__name__}")
            return await original_write(session, function, *args, **kwargs)

        async def commit(session):
            calls.append("commit")
            return await original_commit(session)

        with (
            patch.object(DbSession, "write", write),
            patch.object(DbSession, "commit", commit),
        ):
            action()
        return calls

    def test_the_request_does_no_account_dependent_work_before_the_response(
        self,
    ) -> None:
        sent: list[str] = []

        async def record(identifier: str) -> None:
            sent.append(identifier)

        foreground = []
        with patch("app.routers.ui.pin_login.send_login_code", new=record):
            for identifier in ("admin", "nobody", "gone", "ghost"):
                with self._client() as client:
                    token = self._token(client, "/login/pin")
                    foreground.append(
                        self._database_calls(
                            lambda client=client, identifier=identifier, token=token: (
                                client.post(
                                    "/login/pin/request",
                                    data={
                                        "identifier": identifier,
                                        "next": "/",
                                        "csrf_token": token,
                                        "captcha_token": "t",
                                    },
                                )
                            )
                        )
                    )
        self.assertEqual(sent, ["admin", "nobody", "gone", "ghost"])
        self.assertEqual(foreground, [[]] * 4)

    def test_a_wrong_code_costs_the_same_writes_for_every_kind_of_identifier(
        self,
    ) -> None:
        observed = []
        for identifier in ("admin", "nobody", "gone", "ghost", "nobody@example.com"):
            with self._client() as client:
                self._request_code(client, identifier)
                token = self._token(client, "/login/pin")
                observed.append(
                    self._database_calls(
                        lambda client=client, token=token: client.post(
                            "/login/pin", data={"code": "000000", "csrf_token": token}
                        )
                    )
                )
        self.assertEqual(observed[0], ["write:_register_attempt", "commit"])
        self.assertEqual(observed, [observed[0]] * 5)

    def test_the_password_form_stays_available_in_this_mode(self) -> None:
        with self._client() as client:
            self.assertIn("Sign in with an email code", client.get("/login").text)
            self.assertEqual(self._password_login(client).headers["location"], "/")

    def test_the_request_form_needs_a_valid_captcha(self) -> None:
        with (
            self._client() as client,
            patch(
                "app.routers.ui.pin_login.verify_captcha_token",
                return_value=CaptchaOutcome.INVALID,
            ),
        ):
            response = self._request_code(client, "admin")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.smtp.messages, [])


class PinRoutesHiddenTests(_PinLoginCase):
    def test_the_pin_routes_and_the_login_link_are_hidden_unless_the_mode_allows_them(
        self,
    ) -> None:
        for mode in ("off", "second_factor"):
            self._run(self._set_mode(mode))
            with self.subTest(mode=mode), self._client() as client:
                self.assertEqual(client.get("/login/pin").headers["location"], "/login")
                self.assertNotIn(
                    "Sign in with an email code", client.get("/login").text
                )
                token = self._token(client, "/login")
                response = client.post(
                    "/login/pin/request",
                    data={
                        "identifier": "admin",
                        "csrf_token": token,
                        "captcha_token": "t",
                    },
                )
                self.assertEqual(response.headers["location"], "/login")
        self.assertEqual(self.smtp.messages, [])

    def test_posting_a_code_without_a_pending_challenge_goes_back_to_the_login(
        self,
    ) -> None:
        with self._client() as client:
            token = self._token(client, "/login")
            for path in ("/login/pin", "/login/pin/resend"):
                response = client.post(
                    path, data={"code": "123456", "csrf_token": token}
                )
                self.assertEqual(response.headers["location"], "/login")


class PendingPinChallengeTests(unittest.TestCase):
    @staticmethod
    def _request(**session: object):
        return SimpleNamespace(session=dict(session))

    def test_a_valid_second_factor_state_is_returned_with_a_sanitized_next_path(
        self,
    ) -> None:
        request = self._request(
            pin_pending_kind="second_factor",
            pin_pending_created_at=time.time(),
            pin_pending_user_id=3,
            pin_pending_fingerprint="abc",
            pin_pending_next="https://evil.example/",
        )
        pending = pending_pin_challenge(request)
        self.assertEqual(
            (pending.kind, pending.user_id, pending.next_path),
            ("second_factor", 3, "/"),
        )

    def test_expired_incomplete_and_unknown_states_are_cleared(self) -> None:
        now = time.time()
        states = [
            {
                "pin_pending_kind": "login",
                "pin_pending_created_at": now - 601,
                "pin_pending_identifier": "a",
            },
            {
                "pin_pending_kind": "login",
                "pin_pending_created_at": now + 3600,
                "pin_pending_identifier": "a",
            },
            {"pin_pending_kind": "login", "pin_pending_created_at": now},
            {
                "pin_pending_kind": "second_factor",
                "pin_pending_created_at": now,
                "pin_pending_user_id": "3",
            },
            {"pin_pending_kind": "other", "pin_pending_created_at": now},
        ]
        for state in states:
            with self.subTest(state=state):
                request = self._request(**state)
                self.assertIsNone(pending_pin_challenge(request))
                self.assertEqual(request.session, {})

    def test_no_state_leaves_the_session_untouched(self) -> None:
        request = self._request(user_id=1)
        self.assertIsNone(pending_pin_challenge(request))
        self.assertEqual(request.session, {"user_id": 1})


class CodeCleanupTests(_PinLoginCase):
    def test_a_successful_sign_in_leaves_no_live_code_behind(self) -> None:
        with self._client() as client:
            self._password_login(client)
            self._submit_code(client, self.smtp.last_code)

        async def row():
            async with self.factory() as session:
                return await mail_pin_repository.get(session, self.admin_id)

        self.assertIsNone(self._run(row()))
