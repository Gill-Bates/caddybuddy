#!/usr/bin/env python3
#
# tests/test_ui_mail_settings.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Email tab, email PIN setup and account email over HTTP, with a real database and a fake SMTP server."""

from __future__ import annotations

import asyncio
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import APIRouter, Request

from app.config.limiter import limiter
from app.config.settings import get_settings
from app.utils.hidden_captcha import CaptchaOutcome
from tests.env_overrides import ModuleEnv, clear_auth_key_caches

_ENV = ModuleEnv()

from fastapi.testclient import TestClient

from app.database.session import get_db_session
from app.dependencies.web import ensure_csrf_token
from app.repositories.app_settings import app_settings_repository
from app.repositories.users import user_repository
from app.routers.ui.auth import router as auth_router
from app.routers.ui.mail_settings import router as mail_settings_router
from app.routers.ui.pin_login import router as pin_router
from app.routers.ui.settings import router as settings_router
from app.services.auth import auth_service, decrypt_stored_secret, encrypt_stored_secret
from tests.db_support import create_test_session_factory
from tests.mail_support import FAILED, FakeSmtp, LogCapture
from tests.ui_test_app import build_ui_test_app, extract_csrf_token

_PASSWORD = "Password123!"
_SMTP_PASSWORD = "smtp-secret-pw-91"
_JSON = {"Accept": "application/json"}
_MAIL_ROUTES = (
    "/settings/mail",
    "/settings/mail/test",
    "/settings/mail/mode",
    "/settings/mail-pin/enable",
    "/settings/mail-pin/confirm",
    "/settings/mail-pin/disable",
    "/settings/account-email",
)
_SMTP_FORM = {
    "smtp_host": "smtp.example.com",
    "smtp_port": "587",
    "smtp_security": "starttls",
    "smtp_verify_certificate": "on",
    "smtp_username": "mailer",
    "smtp_password": _SMTP_PASSWORD,
    "smtp_sender_address": "caddybuddy@example.com",
    "smtp_sender_name": "CaddyBuddy",
}


def tearDownModule() -> None:
    _ENV.restore()
    clear_auth_key_caches()


class _MailSettingsCase(unittest.TestCase):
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
                "app.routers.ui.auth.passkey_service.any_registered", return_value=False
            ),
            patch(
                "app.routers.ui._common.get_onboarding_state",
                new=AsyncMock(return_value=SimpleNamespace(status="completed")),
            ),
            self.smtp.patch(),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self._limiter_enabled = limiter.enabled
        limiter.enabled = False
        self.addCleanup(self._cleanup)
        self.admin_id = self._run(self._seed())

    def _cleanup(self) -> None:
        limiter.enabled = self._limiter_enabled
        self.factory.close()
        self._temp_dir.cleanup()
        get_settings.cache_clear()

    @staticmethod
    def _run(coroutine):
        return asyncio.run(coroutine)

    async def _seed(self) -> int:
        async with self.factory() as session:
            admin = await user_repository.create(
                session,
                username="admin",
                email="admin@example.com",
                password_hash=self.password_hash,
                role="admin",
            )
            await user_repository.create(
                session,
                username="member",
                email="member@example.com",
                password_hash=self.password_hash,
                role="user",
            )
            await session.commit()
            return admin.id

    async def _configure_smtp(self, *, tested: bool, mode: str = "off") -> None:
        from app.services.mail_settings import get_smtp_settings, settings_fingerprint

        values = {
            "smtp_host": "smtp.example.com",
            "smtp_sender_address": "caddybuddy@example.com",
            "smtp_username": "mailer",
            "smtp_password": encrypt_stored_secret(_SMTP_PASSWORD),
            "mail_pin_mode": mode,
        }
        async with self.factory() as session:
            for key, value in values.items():
                await app_settings_repository.set(session, key, value)
            if tested:
                fingerprint = settings_fingerprint(await get_smtp_settings(session))
                await app_settings_repository.set(
                    session, "smtp_test_fingerprint", fingerprint
                )
            await session.commit()

    async def _read(self, action):
        async with self.factory() as session:
            return await action(session)

    def _client(self) -> TestClient:
        async def _session():
            async with self.factory() as session:
                yield session

        router = APIRouter()
        router.include_router(auth_router)
        router.include_router(pin_router)
        router.include_router(settings_router)
        router.include_router(mail_settings_router)
        app = build_ui_test_app(
            router,
            session_override=_session,
            stub_routes=[
                ("GET", "/", "home_page"),
                ("GET", "/sites", "sites_page"),
                ("GET", "/caddyfile", "caddyfile_page"),
                ("POST", "/logout", "logout_action"),
            ],
        )
        app.dependency_overrides[get_db_session] = _session

        @app.get("/csrf-token")
        async def csrf_token(request: Request) -> dict[str, str]:
            return {"token": ensure_csrf_token(request)}

        return TestClient(app, follow_redirects=False)

    def _login(self, client: TestClient, username: str = "admin") -> None:
        page = client.get("/login").text
        response = client.post(
            "/login",
            data={
                "username": username,
                "password": _PASSWORD,
                "next": "/",
                "csrf_token": extract_csrf_token(page),
                "captcha_token": "t",
            },
        )
        self.assertEqual(response.status_code, 303, response.text)

    def _signed_in_client(self, username: str = "admin") -> TestClient:
        client = self._client()
        self._login(client, username)
        return client

    @staticmethod
    def _token(client: TestClient) -> str:
        return client.get("/csrf-token").json()["token"]

    def _post(self, client: TestClient, path: str, *, json: bool = True, **fields: str):
        data = {"csrf_token": self._token(client), **fields}
        return client.post(path, data=data, headers=_JSON if json else {})

    def _user(self) -> object:
        return self._run(
            self._read(
                lambda session: user_repository.get_by_id(session, self.admin_id)
            )
        )

    def _setting(self, key: str) -> str:
        return self._run(
            self._read(lambda session: app_settings_repository.get(session, key))
        )

    def _enable_totp(self) -> None:
        async def action(session) -> None:
            user = await user_repository.get_by_id(session, self.admin_id)
            await user_repository.start_otp_enrollment(session, user, "secret-token")
            await user_repository.confirm_otp_enrollment(
                session,
                user,
                encrypted_secret="secret-token",
                recovery_codes="[]",
                counter=1,
            )
            await session.commit()

        self._run(self._read(action))

    def _turn_on_mail_pin(self, client: TestClient) -> None:
        # Through the routes, so the session is re-issued the way a real user's would be.
        started = self._post(
            client, "/settings/mail-pin/enable", current_password=_PASSWORD
        )
        self.assertEqual(started.status_code, 303, started.text)
        confirmed = self._post(
            client, "/settings/mail-pin/confirm", code=self.smtp.last_code
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertTrue(self._user().mail_pin_enabled)

    def _ignore_state_in_fingerprint(self) -> None:
        # Lets a test change account state in the database behind a live session.
        patcher = patch(
            "app.dependencies.web.user_session_fingerprint", return_value="fixed"
        )
        patcher.start()
        self.addCleanup(patcher.stop)


class AccessTests(_MailSettingsCase):
    def test_anonymous_visitors_are_denied_on_every_route(self) -> None:
        with self._client() as client:
            for path in _MAIL_ROUTES:
                with self.subTest(path=path):
                    response = self._post(client, path)
                    self.assertEqual(response.status_code, 401)
            self.assertEqual(
                client.get("/settings/mail-pin").headers["location"], "/login"
            )

    def test_non_admins_are_denied_on_every_route(self) -> None:
        with self._signed_in_client("member") as client:
            for path in _MAIL_ROUTES:
                with self.subTest(path=path):
                    self.assertEqual(self._post(client, path).status_code, 403)
            self.assertEqual(client.get("/settings/mail-pin").headers["location"], "/")

    def test_every_post_route_requires_a_csrf_token(self) -> None:
        self._run(self._configure_smtp(tested=True))
        with self._signed_in_client() as client:
            for path in _MAIL_ROUTES:
                with self.subTest(path=path):
                    response = client.post(
                        path,
                        data={"csrf_token": "wrong", "mode": "login"},
                        headers=_JSON,
                    )
                    self.assertEqual(response.status_code, 403)
        self.assertEqual(self._setting("mail_pin_mode"), "off")

    def test_password_is_required_for_the_account_methods(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        with self._signed_in_client() as client:
            for path, fields in (
                ("/settings/mail-pin/enable", {}),
                ("/settings/mail-pin/disable", {}),
                ("/settings/account-email", {"email": "new@example.com"}),
            ):
                with self.subTest(path=path):
                    response = self._post(
                        client, path, current_password="wrong", **fields
                    )
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(
                        response.json()["message"], "Current password is incorrect."
                    )
        self.assertEqual(self.smtp.messages, [])
        self.assertEqual(self._user().email, "admin@example.com")


class DeliverySettingsTests(_MailSettingsCase):
    def test_saved_password_is_encrypted_and_never_rendered(self) -> None:
        with self._signed_in_client() as client:
            response = self._post(client, "/settings/mail", **_SMTP_FORM)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(_SMTP_PASSWORD, response.text)
            stored = self._setting("smtp_password")
            self.assertTrue(stored)
            self.assertNotEqual(stored, _SMTP_PASSWORD)
            page = client.get("/settings")
            self.assertEqual(page.status_code, 200)
            for secret in (_SMTP_PASSWORD, stored):
                self.assertNotIn(secret, page.text)
            self.assertIn('placeholder="Saved"', page.text)
            self.assertIn('value="smtp.example.com"', page.text)

    def test_a_blank_password_keeps_the_stored_one(self) -> None:
        with self._signed_in_client() as client:
            self._post(client, "/settings/mail", **_SMTP_FORM)
            response = self._post(
                client,
                "/settings/mail",
                **{**_SMTP_FORM, "smtp_password": "", "smtp_port": "465"},
            )
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            decrypt_stored_secret(self._setting("smtp_password")), _SMTP_PASSWORD
        )
        self.assertEqual(self._setting("smtp_port"), "465")

    def test_invalid_settings_are_refused_with_a_message(self) -> None:
        with self._signed_in_client() as client:
            response = self._post(
                client, "/settings/mail", **{**_SMTP_FORM, "smtp_port": "70000"}
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["message"], "The port must be a number between 1 and 65535."
        )
        self.assertEqual(self._setting("smtp_host"), "")

    def test_delivery_settings_are_frozen_while_a_mode_is_on(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="login"))
        with self._signed_in_client() as client:
            refused = self._post(
                client,
                "/settings/mail",
                **{**_SMTP_FORM, "smtp_host": "other.example.com"},
            )
            allowed = self._post(
                client,
                "/settings/mail",
                **{**_SMTP_FORM, "smtp_password": "", "smtp_sender_name": "Edge"},
            )
            page = client.get("/settings").text
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Switch the email PIN mode to Off", refused.json()["message"])
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(self._setting("smtp_sender_name"), "Edge")
        self.assertIn('id="smtp-locked-notice"', page)
        self.assertNotIn('id="smtp_host"', page)
        self.assertIn('name="smtp_host" value="smtp.example.com"', page)


class TestMailTests(_MailSettingsCase):
    def test_test_mail_goes_to_the_account_address_and_unlocks_the_modes(self) -> None:
        self._run(self._configure_smtp(tested=False))
        with self._signed_in_client() as client:
            before = self._post(client, "/settings/mail/mode", mode="login")
            sent = self._post(client, "/settings/mail/test")
            after = self._post(client, "/settings/mail/mode", mode="login")
        self.assertEqual(before.status_code, 400)
        self.assertIn("test email", before.json()["message"])
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(self.smtp.recipients, ["admin@example.com"])
        self.assertNotIn("admin@example.com", sent.json()["message"])
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(self._setting("mail_pin_mode"), "login")

    def test_a_failed_test_mail_reports_the_reason_and_keeps_the_modes_locked(
        self,
    ) -> None:
        self._run(self._configure_smtp(tested=False))
        failing = FakeSmtp(FAILED)
        with failing.patch(), self._signed_in_client() as client, LogCapture() as logs:
            sent = self._post(client, "/settings/mail/test")
            mode = self._post(client, "/settings/mail/mode", mode="second_factor")
        self.assertEqual(sent.status_code, 502)
        self.assertIn("Could not connect", sent.json()["message"])
        self.assertEqual(mode.status_code, 400)
        self.assertEqual(self._setting("mail_pin_mode"), "off")
        self.assertFalse(any(_SMTP_PASSWORD in line for line in logs.lines))
        self.assertNotIn(_SMTP_PASSWORD, sent.text)

    def test_test_mail_needs_an_account_address(self) -> None:
        self._run(self._configure_smtp(tested=False))
        with self._signed_in_client() as client:
            self._post(
                client,
                "/settings/account-email",
                current_password=_PASSWORD,
                email="x@example.com",
            )
            self._run(self._read(self._clear_email))
            response = self._post(client, "/settings/mail/test")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.smtp.messages, [])

    async def _clear_email(self, session) -> None:
        await session.write(
            lambda c: c.execute(
                "UPDATE users SET email = NULL WHERE id = ?", (self.admin_id,)
            )
        )
        await session.commit()


class ModeTests(_MailSettingsCase):
    def test_unknown_mode_is_refused(self) -> None:
        with self._signed_in_client() as client:
            response = self._post(client, "/settings/mail/mode", mode="always")
        self.assertEqual(response.status_code, 400)

    def test_leaving_second_factor_clears_every_account_and_keeps_the_admin_signed_in(
        self,
    ) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        with self._signed_in_client() as client:
            self._turn_on_mail_pin(client)
            response = self._post(client, "/settings/mail/mode", mode="login")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("1 account(s)", response.json()["message"])
            self.assertEqual(client.get("/settings").status_code, 200)
        self.assertFalse(self._user().mail_pin_enabled)
        self.assertEqual(self._setting("mail_pin_mode"), "login")


class EnrollmentTests(_MailSettingsCase):
    def _begin(self, client: TestClient):
        return self._post(
            client, "/settings/mail-pin/enable", json=False, current_password=_PASSWORD
        )

    def test_enrolment_confirms_the_mailbox_before_the_method_turns_on(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        with self._signed_in_client() as client:
            started = self._begin(client)
            self.assertEqual(
                (started.status_code, started.headers["location"]),
                (303, "/settings/mail-pin"),
            )
            self.assertEqual(self.smtp.recipients, ["admin@example.com"])
            page = client.get("/settings/mail-pin")
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers["cache-control"], "no-store")
            self.assertIn('autocomplete="one-time-code"', page.text)
            self.assertIn('inputmode="numeric"', page.text)
            self.assertIn('maxlength="6"', page.text)
            self.assertFalse(self._user().mail_pin_enabled)
            code = self.smtp.last_code
            wrong = "000000" if code != "000000" else "111111"
            rejected = client.post(
                "/settings/mail-pin/confirm",
                data={"csrf_token": self._token(client), "code": wrong},
            )
            self.assertEqual(rejected.status_code, 403)
            self.assertFalse(self._user().mail_pin_enabled)
            confirmed = client.post(
                "/settings/mail-pin/confirm",
                data={"csrf_token": self._token(client), "code": code},
            )
            self.assertEqual(confirmed.status_code, 303, confirmed.text)
            self.assertEqual(client.get("/settings").status_code, 200)
        self.assertTrue(self._user().mail_pin_enabled)

    def test_the_setup_page_is_not_offered_without_a_usable_mode(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="login"))
        with self._signed_in_client() as client:
            response = client.get("/settings/mail-pin")
        self.assertEqual(
            response.headers["location"], "/settings#settingsSecurityPanel"
        )

    def test_mail_pin_is_refused_while_the_authenticator_app_is_on(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        self._ignore_state_in_fingerprint()
        with self._signed_in_client() as client:
            self._enable_totp()
            response = self._begin_json(client)
        self.assertEqual(response.status_code, 409)
        self.assertIn("authenticator app", response.json()["message"])
        self.assertEqual(self.smtp.messages, [])
        self.assertFalse(self._user().mail_pin_enabled)

    def test_the_authenticator_app_is_refused_while_mail_pin_is_on(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        with self._signed_in_client() as client:
            self._turn_on_mail_pin(client)
            response = self._post(
                client, "/settings/two-factor/enable", current_password=_PASSWORD
            )
        self.assertEqual(response.status_code, 409)
        user = self._user()
        self.assertFalse(user.otp_enabled)
        self.assertIsNone(user.otp_secret)
        self.assertTrue(user.mail_pin_enabled)

    def test_a_delivery_failure_is_reported_without_a_code_page(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        with FakeSmtp(FAILED).patch(), self._signed_in_client() as client:
            response = self._post(
                client, "/settings/mail-pin/enable", current_password=_PASSWORD
            )
        self.assertEqual(response.status_code, 502)
        self.assertFalse(self._user().mail_pin_enabled)

    def test_disabling_needs_the_password_and_turns_the_method_off(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        with self._signed_in_client() as client:
            self._turn_on_mail_pin(client)
            response = self._post(
                client, "/settings/mail-pin/disable", current_password=_PASSWORD
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(client.get("/settings").status_code, 200)
        self.assertFalse(self._user().mail_pin_enabled)

    def _begin_json(self, client: TestClient):
        return self._post(
            client, "/settings/mail-pin/enable", current_password=_PASSWORD
        )


class AccountEmailTests(_MailSettingsCase):
    def test_a_new_address_turns_mail_pin_off_until_it_is_confirmed_again(self) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        with self._signed_in_client() as client:
            self._turn_on_mail_pin(client)
            response = self._post(
                client,
                "/settings/account-email",
                current_password=_PASSWORD,
                email="New@Example.com",
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(client.get("/settings").status_code, 200)
        user = self._user()
        self.assertEqual(user.email, "new@example.com")
        self.assertFalse(user.mail_pin_enabled)

    def test_an_address_of_another_account_or_an_invalid_one_is_refused(self) -> None:
        with self._signed_in_client() as client:
            duplicate = self._post(
                client,
                "/settings/account-email",
                current_password=_PASSWORD,
                email="member@example.com",
            )
            invalid = self._post(
                client,
                "/settings/account-email",
                current_password=_PASSWORD,
                email="nope",
            )
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self._user().email, "admin@example.com")


_ID_RE = re.compile(r'\bid="([^"]+)"')


class SettingsPageStateTests(_MailSettingsCase):
    def _page(self, prepare=None) -> str:
        with self._signed_in_client() as client:
            if prepare is not None:
                prepare(client)
            response = client.get("/settings")
        self.assertEqual(response.status_code, 200)
        return response.text

    def _assert_well_formed(self, html: str) -> None:
        ids = _ID_RE.findall(html)
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        self.assertEqual(html.count("<div"), html.count("</div>"))

    def test_with_the_mode_off_the_mail_pin_card_is_locked_with_a_reason(self) -> None:
        html = self._page()
        self._assert_well_formed(html)
        self.assertIn('id="settingsMailTab"', html)
        self.assertIn('id="mail-pin-locked-reason"', html)
        self.assertIn('Turn on "Email PIN after password"', html)
        self.assertIn('id="mail-mode-second-factor"', html)
        self.assertRegex(html, r'id="mail-mode-second-factor"[^>]*disabled')
        self.assertIn("Accounts that use two-factor with an authenticator", html)
        self.assertNotIn('id="two-factor-locked-reason"', html)

    def test_with_the_authenticator_app_on_the_mail_pin_card_names_it_as_the_reason(
        self,
    ) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        self._ignore_state_in_fingerprint()
        html = self._page(lambda client: self._enable_totp())
        self._assert_well_formed(html)
        self.assertIn("Turn off the authenticator app first", html)
        self.assertNotIn('id="enable-mail-pin-password"', html)
        self.assertIn('id="disable-otp-password"', html)

    def test_with_mail_pin_on_the_authenticator_card_is_locked_with_a_reason(
        self,
    ) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        html = self._page(self._turn_on_mail_pin)
        self._assert_well_formed(html)
        self.assertIn('id="two-factor-locked-reason"', html)
        self.assertNotIn('id="enable-otp-password"', html)
        self.assertIn('id="disable-mail-pin-password"', html)

    def test_with_the_mode_on_and_no_second_factor_the_mail_pin_form_is_offered(
        self,
    ) -> None:
        self._run(self._configure_smtp(tested=True, mode="second_factor"))
        html = self._page()
        self._assert_well_formed(html)
        self.assertIn('id="enable-mail-pin-password"', html)
        self.assertIn('id="enable-otp-password"', html)
        self.assertNotIn('id="mail-pin-locked-reason"', html)
        self.assertIn("js-confirm", html[html.index('id="mail-pin-mode-form"') :])


class MailPinSetupTemplateTests(unittest.TestCase):
    def test_the_template_uses_unique_ids_and_balanced_divs(self) -> None:
        source = Path("app/templates/mail_pin_setup.html").read_text(encoding="utf-8")
        ids = _ID_RE.findall(source)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(source.count("<div"), source.count("</div>"))
