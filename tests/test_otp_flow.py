#!/usr/bin/env python3
#
# tests/test_otp_flow.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""End-to-end TOTP flows against a real temporary SQLite database."""

from __future__ import annotations

import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.config.limiter import limiter
from app.config.settings import get_settings
from app.database.session import DbSession
from app.utils.hidden_captcha import CaptchaOutcome
from tests.env_overrides import ModuleEnv, clear_auth_key_caches

_ENV = ModuleEnv()

from fastapi.testclient import TestClient

import app.services.auth as auth_module
from app.models.entities import User
from app.repositories.users import user_repository
from app.routers.ui.auth import router as auth_router
from app.services.auth import SecondFactor, SecondFactorConflictError, auth_service
from app.services.runtime_settings import MailPinMode
from tests.db_support import create_test_session_factory
from tests.totp_oracle import totp_code
from tests.ui_test_app import build_ui_test_app, extract_csrf_token

_USERNAME = "admin"
_PASSWORD = "Password123!"


def tearDownModule() -> None:
    _ENV.restore()
    clear_auth_key_caches()


class _FixedClock:
    """Controls the TOTP time step without touching the global ``time`` module."""

    def __init__(self) -> None:
        self.counter = int(time.time()) // 30

    def time(self) -> float:
        return self.counter * 30 + 5.0


class _OtpDatabaseTestCase(unittest.IsolatedAsyncioTestCase):
    """Temporary SQLite database with one admin account and a controllable TOTP clock."""

    async def asyncSetUp(self) -> None:
        _ENV.apply()
        clear_auth_key_caches()

        self._temp_dir = tempfile.TemporaryDirectory()
        database_path = Path(self._temp_dir.name) / "otp.db"
        self.session_factory = create_test_session_factory(database_path)

        self.clock = _FixedClock()
        self._clock_patcher = patch("app.utils.otp.time", new=SimpleNamespace(time=self.clock.time))
        self._clock_patcher.start()

        async with self.session_factory() as session:
            user = await user_repository.create(
                session,
                username=_USERNAME,
                email=None,
                password_hash=await auth_service.hash_password(_PASSWORD),
                role="admin",
            )
            await session.commit()
            self.user_id = user.id

    async def asyncTearDown(self) -> None:
        self._clock_patcher.stop()
        self.session_factory.close()
        self._temp_dir.cleanup()
        get_settings.cache_clear()
        clear_auth_key_caches()

    async def _load_user(self, session: DbSession) -> User:
        user = await user_repository.get_by_id(session, self.user_id)
        assert user is not None
        return user

    async def _enroll(self) -> tuple[str, list[str]]:
        async with self.session_factory() as session:
            user = await self._load_user(session)
            secret = await auth_service.begin_otp_enrollment(session, user)
            await session.commit()
        self.assertIsNotNone(secret)

        async with self.session_factory() as session:
            user = await self._load_user(session)
            self.assertFalse(user.otp_enabled)
            self.assertEqual(auth_service.pending_otp_secret(user), secret)
            self.assertNotEqual(user.otp_secret, secret, "OTP secret must be encrypted at rest.")
            recovery_codes = await auth_service.confirm_otp_enrollment(
                session, user, totp_code(secret, self.clock.counter)
            )
            await session.commit()
        self.assertIsNotNone(recovery_codes)
        return secret, recovery_codes

    async def _store_legacy_recovery_codes(self, codes: list[str]) -> list[str]:
        """Replace the stored list with plain HMAC-SHA256 digests, as an earlier release wrote them."""
        key = hmac.digest(auth_module._password_pepper_bytes(), b"caddybuddy-otp-recovery-v1", hashlib.sha256)
        digests = [hmac.digest(key, code.encode("ascii"), hashlib.sha256).hex() for code in codes]
        async with self.session_factory() as session:
            user = await self._load_user(session)
            replaced = await user_repository.consume_recovery_code(
                session,
                user,
                previous_codes=user.otp_recovery_codes,
                remaining_codes=json.dumps(digests, separators=(",", ":")),
            )
            await session.commit()
        self.assertTrue(replaced)
        return digests

    async def _stored_recovery_digests(self) -> list[str]:
        async with self.session_factory() as session:
            return json.loads((await self._load_user(session)).otp_recovery_codes or "[]")

    async def _verify(self, code: str) -> str | None:
        async with self.session_factory() as session:
            user = await self._load_user(session)
            method = await auth_service.verify_otp_factor(session, user, code)
            await session.commit()
        return method


class OtpFlowIntegrationTests(_OtpDatabaseTestCase):
    async def test_enrollment_rejects_wrong_confirmation_code(self) -> None:
        async with self.session_factory() as session:
            user = await self._load_user(session)
            secret = await auth_service.begin_otp_enrollment(session, user)
            await session.commit()

        async with self.session_factory() as session:
            user = await self._load_user(session)
            stale_code = totp_code(secret, self.clock.counter - 1)
            self.assertIsNone(await auth_service.confirm_otp_enrollment(session, user, stale_code))
            await session.commit()

        async with self.session_factory() as session:
            user = await self._load_user(session)
            self.assertFalse(user.otp_enabled)
            self.assertIsNone(user.otp_recovery_codes)

    async def test_enrolled_totp_code_is_single_use(self) -> None:
        secret, _recovery_codes = await self._enroll()

        # The confirmation already consumed the current step.
        self.assertIsNone(await self._verify(totp_code(secret, self.clock.counter)))

        self.clock.counter += 1
        next_code = totp_code(secret, self.clock.counter)
        self.assertEqual(await self._verify(next_code), "totp")
        self.assertIsNone(await self._verify(next_code))

    async def test_recovery_codes_are_hashed_and_single_use(self) -> None:
        _secret, recovery_codes = await self._enroll()

        async with self.session_factory() as session:
            stored = (await self._load_user(session)).otp_recovery_codes or ""
        for code in recovery_codes:
            self.assertNotIn(code, stored)

        key = hmac.digest(auth_module._password_pepper_bytes(), b"caddybuddy-otp-recovery-v1", hashlib.sha256)
        legacy_digests = {hmac.digest(key, code.encode("ascii"), hashlib.sha256).hex() for code in recovery_codes}
        self.assertFalse(legacy_digests & set(json.loads(stored)), "New codes must not use the legacy digest format.")

        self.assertEqual(await self._verify(recovery_codes[0].upper()), "recovery")
        self.assertIsNone(await self._verify(recovery_codes[0]))
        self.assertEqual(await self._verify(recovery_codes[1]), "recovery")
        self.assertIsNone(await self._verify("0123456789abcdef"))

    async def test_legacy_recovery_codes_are_accepted_once_next_to_the_totp_secret(self) -> None:
        secret, recovery_codes = await self._enroll()
        digests = await self._store_legacy_recovery_codes(recovery_codes)

        self.assertEqual(await self._verify(recovery_codes[0].upper()), "recovery")
        self.assertIsNone(await self._verify(recovery_codes[0]))
        self.assertEqual(await self._stored_recovery_digests(), digests[1:])
        self.assertIsNone(await self._verify("0123456789abcdef"))
        self.assertIsNone(await self._verify(digests[1]))
        self.assertEqual(await self._stored_recovery_digests(), digests[1:])

        # The encrypted secret and the replay marker are untouched by the legacy path.
        self.assertIsNone(await self._verify(totp_code(secret, self.clock.counter)))
        self.clock.counter += 1
        self.assertEqual(await self._verify(totp_code(secret, self.clock.counter)), "totp")

    async def test_concurrent_use_of_one_legacy_recovery_code_succeeds_once(self) -> None:
        _secret, recovery_codes = await self._enroll()
        await self._store_legacy_recovery_codes(recovery_codes)

        async with self.session_factory() as first, self.session_factory() as second:
            user_first = await self._load_user(first)
            user_second = await self._load_user(second)
            self.assertEqual(await auth_service.verify_otp_factor(first, user_first, recovery_codes[0]), "recovery")
            await first.commit()
            self.assertIsNone(await auth_service.verify_otp_factor(second, user_second, recovery_codes[0]))
            await second.commit()

    async def test_disable_removes_all_otp_credentials(self) -> None:
        secret, recovery_codes = await self._enroll()

        async with self.session_factory() as session:
            user = await self._load_user(session)
            self.assertTrue(await auth_service.disable_otp(session, user))
            await session.commit()

        async with self.session_factory() as session:
            user = await self._load_user(session)
            self.assertFalse(user.otp_enabled)
            self.assertIsNone(user.otp_secret)
            self.assertIsNone(user.otp_recovery_codes)
            self.assertIsNone(user.otp_last_verified_counter)

        self.clock.counter += 1
        self.assertIsNone(await self._verify(totp_code(secret, self.clock.counter)))
        self.assertIsNone(await self._verify(recovery_codes[0]))


class SecondFactorExclusionTests(_OtpDatabaseTestCase):
    async def test_totp_enrollment_is_refused_while_mail_pin_is_on(self) -> None:
        async with self.session_factory() as session:
            user = await self._load_user(session)
            await user_repository.enable_mail_pin(session, user)
            await session.commit()
            with self.assertRaises(SecondFactorConflictError):
                await auth_service.begin_otp_enrollment(session, user)
            with self.assertRaises(SecondFactorConflictError):
                await auth_service.confirm_otp_enrollment(session, user, "123456")
            self.assertIsNone(user.otp_secret)
    async def test_required_second_factor_follows_the_account_and_the_mode(self) -> None:
        async with self.session_factory() as session:
            user = await self._load_user(session)
            with patch("app.services.auth.get_mail_pin_mode", return_value=MailPinMode.SECOND_FACTOR):
                self.assertIs(await auth_service.required_second_factor(session, user), SecondFactor.NONE)
                await user_repository.enable_mail_pin(session, user)
                self.assertIs(await auth_service.required_second_factor(session, user), SecondFactor.MAIL_PIN)
            for mode in (MailPinMode.OFF, MailPinMode.LOGIN):
                with patch("app.services.auth.get_mail_pin_mode", return_value=mode):
                    self.assertIs(await auth_service.required_second_factor(session, user), SecondFactor.NONE)
    async def test_totp_wins_when_a_hand_edited_row_has_both_flags(self) -> None:
        async with self.session_factory() as session:
            user = await self._load_user(session)
            user.otp_enabled = True
            user.mail_pin_enabled = True
            self.assertIs(await auth_service.required_second_factor(session, user), SecondFactor.TOTP)
class OtpLoginIntegrationTests(_OtpDatabaseTestCase):
    """Drive the browser login routes against the same real database."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self._captcha_patcher = patch("app.routers.ui.auth.verify_captcha_token", return_value=CaptchaOutcome.OK)
        self._captcha_patcher.start()
        self._limiter_enabled = limiter.enabled
        limiter.enabled = False

    async def asyncTearDown(self) -> None:
        limiter.enabled = self._limiter_enabled
        self._captcha_patcher.stop()
        await super().asyncTearDown()

    def _build_client(self) -> TestClient:
        session_factory = self.session_factory

        async def _session_override():
            async with session_factory() as session:
                yield session

        app = build_ui_test_app(auth_router, session_override=_session_override, stub_routes=[])
        return TestClient(app)

    def _submit_password(self, client: TestClient):
        login_page = client.get("/login")
        return client.post(
            "/login",
            data={
                "username": _USERNAME,
                "password": _PASSWORD,
                "next": "/sites",
                "csrf_token": extract_csrf_token(login_page.text),
            },
            follow_redirects=False,
        )

    def _submit_code(self, client: TestClient, code: str):
        otp_page = client.get("/login/otp", follow_redirects=False)
        self.assertEqual(otp_page.status_code, 200)
        return client.post(
            "/login/otp",
            data={"code": code, "csrf_token": extract_csrf_token(otp_page.text)},
            follow_redirects=False,
        )

    async def test_login_requires_fresh_second_factor(self) -> None:
        secret, recovery_codes = await self._enroll()
        self.clock.counter += 1
        code = totp_code(secret, self.clock.counter)

        with self._build_client() as client:
            password_step = self._submit_password(client)
            self.assertEqual(password_step.headers["location"], "/login/otp")
            accepted = self._submit_code(client, code)
        self.assertEqual(accepted.status_code, 303)
        self.assertEqual(accepted.headers["location"], "/sites")

        async with self.session_factory() as session:
            self.assertIsNotNone((await self._load_user(session)).last_login)

        with self._build_client() as client:
            self._submit_password(client)
            replayed = self._submit_code(client, code)
            self.assertEqual(replayed.status_code, 403)
            self.assertIn("Invalid authentication code.", replayed.text)

            recovered = self._submit_code(client, recovery_codes[0])
        self.assertEqual(recovered.status_code, 303)
        self.assertEqual(recovered.headers["location"], "/sites")

        with self._build_client() as client:
            self._submit_password(client)
            reused_recovery = self._submit_code(client, recovery_codes[0])
        self.assertEqual(reused_recovery.status_code, 403)

    async def test_login_accepts_a_legacy_recovery_code_once(self) -> None:
        _secret, recovery_codes = await self._enroll()
        await self._store_legacy_recovery_codes(recovery_codes)

        with self._build_client() as client:
            self._submit_password(client)
            accepted = self._submit_code(client, recovery_codes[2])
        self.assertEqual(accepted.status_code, 303)
        self.assertEqual(accepted.headers["location"], "/sites")

        with self._build_client() as client:
            self._submit_password(client)
            reused = self._submit_code(client, recovery_codes[2])
        self.assertEqual(reused.status_code, 403)


if __name__ == "__main__":
    unittest.main()
