#!/usr/bin/env python3
#
# tests/test_mail_pin.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Mail PIN storage and service rules against a real temporary SQLite database."""

from __future__ import annotations

import asyncio
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from gillbates_auth_toolkit import verify_login_code

from app.config.settings import get_settings
from tests.env_overrides import ModuleEnv, clear_auth_key_caches

_ENV = ModuleEnv()

from app.models.base import utc_now
from app.repositories import mail_pin as mail_pin_repository_module
from app.repositories.app_settings import app_settings_repository
from app.repositories.mail_pin import mail_pin_repository
from app.repositories.users import user_repository
from app.services import mail_pin as mail_pin_service
from app.services.auth import SecondFactorConflictError, mail_pin_key
from app.services.mail_pin import StartResult
from tests.db_support import create_test_session_factory
from tests.mail_support import FAILED, UNCERTAIN, FakeSmtp, LogCapture

_HASH = "$2b$12$" + "a" * 53


def tearDownModule() -> None:
    _ENV.restore()
    clear_auth_key_caches()


class MailPinDatabaseCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        _ENV.apply()
        clear_auth_key_caches()
        self._temp_dir = tempfile.TemporaryDirectory()
        self.session_factory = create_test_session_factory(
            Path(self._temp_dir.name) / "pin.db"
        )
        async with self.session_factory() as session:
            self.user = await user_repository.create(
                session,
                username="admin",
                email="admin@example.com",
                password_hash=_HASH,
                role="admin",
            )
            for key, value in {
                "mail_pin_mode": "second_factor",
                "smtp_host": "smtp.example.com",
                "smtp_sender_address": "noreply@example.com",
            }.items():
                await app_settings_repository.set(session, key, value)
            await session.commit()
        self.smtp = FakeSmtp()

    async def asyncTearDown(self) -> None:
        self.session_factory.close()
        self._temp_dir.cleanup()
        get_settings.cache_clear()
        clear_auth_key_caches()

    async def _request(self, purpose: str = "login", **kwargs):
        async with self.session_factory() as session:
            return await mail_pin_service.request_code(
                session, self.user, purpose, **kwargs
            )

    async def _check(self, code: object, purpose: str = "login", **kwargs) -> bool:
        async with self.session_factory() as session:
            return await mail_pin_service.check_code(
                session, self.user, purpose, code, **kwargs
            )

    async def _row(self):
        async with self.session_factory() as session:
            return await mail_pin_repository.get(session, self.user.id)


class MailPinCodeTests(MailPinDatabaseCase):
    async def test_code_has_six_digits_and_is_stored_only_as_a_keyed_digest(
        self,
    ) -> None:
        issued = await self._request()
        row = await self._row()
        self.assertRegex(issued.code, r"^\d{6}$")
        self.assertNotEqual(row.code_digest, issued.code)
        self.assertNotIn(issued.code, repr(row))
        self.assertTrue(
            verify_login_code(
                mail_pin_key(), f"{self.user.id}:login", issued.code, row.code_digest
            )
        )
        self.assertFalse(
            verify_login_code(
                b"another-key".ljust(32),
                f"{self.user.id}:login",
                issued.code,
                row.code_digest,
            )
        )

    async def test_code_is_valid_for_ten_minutes_only(self) -> None:
        now = utc_now()
        await self._request(now=now)
        self.assertFalse(await self._check("000000", now=now + timedelta(minutes=1)))
        issued = await self._request(now=now)
        self.assertFalse(
            await self._check(issued.code, now=now + timedelta(minutes=10, seconds=1))
        )
        issued = await self._request(now=now)
        self.assertTrue(await self._check(issued.code, now=now + timedelta(minutes=9)))

    async def test_code_is_single_use(self) -> None:
        issued = await self._request()
        self.assertTrue(await self._check(issued.code))
        self.assertFalse(await self._check(issued.code))
        self.assertIsNone(await self._row())

    async def test_concurrent_redemptions_succeed_exactly_once(self) -> None:
        issued = await self._request()
        results = await asyncio.gather(*(self._check(issued.code) for _ in range(4)))
        self.assertEqual(results.count(True), 1)

    async def test_fifth_failed_attempt_kills_the_code_even_for_the_right_digits(
        self,
    ) -> None:
        issued = await self._request()
        wrong = "000000" if issued.code != "000000" else "111111"
        for _ in range(5):
            self.assertFalse(await self._check(wrong))
        self.assertFalse(await self._check(issued.code))
        self.assertEqual((await self._row()).failed_attempts, 5)

    async def test_the_fifth_attempt_may_still_succeed(self) -> None:
        issued = await self._request()
        wrong = "000000" if issued.code != "000000" else "111111"
        for _ in range(4):
            self.assertFalse(await self._check(wrong))
        self.assertTrue(await self._check(issued.code))

    async def test_a_new_request_replaces_the_old_code_and_resets_attempts(
        self,
    ) -> None:
        first = await self._request()
        await self._check("not-digits")
        second = await self._request()
        self.assertEqual((await self._row()).failed_attempts, 0)
        if first.code != second.code:
            self.assertFalse(await self._check(first.code))
            second = await self._request()
        self.assertTrue(await self._check(second.code))

    async def test_a_code_is_bound_to_its_purpose(self) -> None:
        issued = await self._request("enroll")
        self.assertFalse(await self._check(issued.code, "login"))
        self.assertTrue(await self._check(issued.code, "enroll"))

    async def test_malformed_input_never_matches(self) -> None:
        await self._request()
        for submitted in ("", "12345", "1234567", "abcdef", None, 123456):
            self.assertFalse(await self._check(submitted))

    async def test_request_limit_is_five_per_window_and_resets_afterwards(self) -> None:
        now = utc_now()
        for _ in range(5):
            self.assertIsNotNone(await self._request(now=now))
        self.assertIsNone(await self._request(now=now + timedelta(minutes=14)))
        self.assertIsNotNone(await self._request(now=now + timedelta(minutes=16)))


class MailPinDeliveryTests(MailPinDatabaseCase):
    async def test_second_factor_mail_carries_the_stored_code_and_logs_none_of_it(
        self,
    ) -> None:
        with LogCapture() as captured, self.smtp.patch():
            async with self.session_factory() as session:
                result = await mail_pin_service.start_second_factor(session, self.user)
        self.assertIs(result, StartResult.SENT)
        self.assertEqual(self.smtp.recipients, ["admin@example.com"])
        code = self.smtp.last_code
        self.assertTrue(await self._check(code))
        self.assertFalse([line for line in captured.lines if code in line])

    async def test_delivery_failure_removes_the_code(self) -> None:
        with FakeSmtp(FAILED).patch():
            async with self.session_factory() as session:
                result = await mail_pin_service.start_second_factor(session, self.user)
        self.assertIs(result, StartResult.DELIVERY_FAILED)
        self.assertIsNone(await self._row())

    async def test_an_uncertain_send_counts_as_sent(self) -> None:
        with FakeSmtp(UNCERTAIN).patch() as _:
            async with self.session_factory() as session:
                result = await mail_pin_service.start_second_factor(session, self.user)
        self.assertIs(result, StartResult.SENT)
        self.assertIsNotNone(await self._row())

    async def test_start_is_rate_limited_per_account(self) -> None:
        with self.smtp.patch():
            results = []
            for _ in range(6):
                async with self.session_factory() as session:
                    results.append(
                        await mail_pin_service.start_second_factor(session, self.user)
                    )
        self.assertEqual(results[:5], [StartResult.SENT] * 5)
        self.assertIs(results[5], StartResult.RATE_LIMITED)
        self.assertEqual(len(self.smtp.messages), 5)


class MailPinEnrollmentTests(MailPinDatabaseCase):
    async def test_enrollment_enables_mail_pin_after_the_code_is_confirmed(
        self,
    ) -> None:
        with self.smtp.patch():
            async with self.session_factory() as session:
                self.assertIs(
                    await mail_pin_service.begin_enrollment(session, self.user),
                    StartResult.SENT,
                )
            async with self.session_factory() as session:
                self.assertFalse(
                    await mail_pin_service.confirm_enrollment(
                        session, self.user, "000000"
                    )
                )
                self.assertFalse(self.user.mail_pin_enabled)
                self.assertTrue(
                    await mail_pin_service.confirm_enrollment(
                        session, self.user, self.smtp.last_code
                    )
                )
        async with self.session_factory() as session:
            self.assertTrue(
                (
                    await user_repository.get_by_id(session, self.user.id)
                ).mail_pin_enabled
            )

    async def test_enrollment_is_refused_with_an_authenticator_app_or_in_the_wrong_mode(
        self,
    ) -> None:
        async with self.session_factory() as session:
            self.user.otp_enabled = True
            with self.assertRaises(SecondFactorConflictError):
                await mail_pin_service.begin_enrollment(session, self.user)
            self.user.otp_enabled = False
            await app_settings_repository.set(session, "mail_pin_mode", "login")
            with self.assertRaises(mail_pin_service.MailPinUnavailableError):
                await mail_pin_service.begin_enrollment(session, self.user)

    async def test_enrollment_needs_an_account_email(self) -> None:
        self.user.email = None
        async with self.session_factory() as session:
            with self.assertRaisesRegex(
                mail_pin_service.MailPinUnavailableError, "email address"
            ):
                await mail_pin_service.begin_enrollment(session, self.user)

    async def test_confirming_loses_the_race_against_totp_enrollment(self) -> None:
        with self.smtp.patch():
            async with self.session_factory() as session:
                await mail_pin_service.begin_enrollment(session, self.user)
            async with self.session_factory() as session:
                await user_repository.start_otp_enrollment(session, self.user, "x")
                await user_repository.confirm_otp_enrollment(
                    session,
                    self.user,
                    encrypted_secret="x",
                    recovery_codes="r",
                    counter=1,
                )
                await session.commit()
            async with self.session_factory() as session:
                self.user.otp_enabled = (
                    False  # stale view of the account, as in a parallel request
                )
                with self.assertRaises(SecondFactorConflictError):
                    await mail_pin_service.confirm_enrollment(
                        session, self.user, self.smtp.last_code
                    )


class MailPinGuessCostTests(MailPinDatabaseCase):
    async def test_a_guess_without_a_live_code_still_writes_a_page_and_changes_nothing(
        self,
    ) -> None:
        connection = self.session_factory.open_connection()
        try:
            before = connection.execute(
                "SELECT value, updated_at FROM app_settings"
            ).fetchall()
            changes = connection.total_changes
            digest = mail_pin_repository_module._register_attempt(
                connection, 0, "login", utc_now(), 5
            )
            connection.commit()
            self.assertIsNone(digest)
            self.assertEqual(connection.total_changes, changes + 1)
            self.assertEqual(
                connection.execute(
                    "SELECT value, updated_at FROM app_settings"
                ).fetchall(),
                before,
            )
        finally:
            connection.close()


class MailPinPasswordlessTests(MailPinDatabaseCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        async with self.session_factory() as session:
            await app_settings_repository.set(session, "mail_pin_mode", "login")
            await session.commit()

    async def _prepare(self, identifier: str):
        async with self.session_factory() as session:
            return await mail_pin_service.prepare_login_code(session, identifier)

    async def test_a_known_account_gets_a_prepared_mail_by_username_or_email(
        self,
    ) -> None:
        for identifier in ("admin", "ADMIN@example.com"):
            prepared = await self._prepare(identifier)
            self.assertIsNotNone(prepared)
            self.assertEqual(prepared.recipient, "admin@example.com")
        self.assertEqual(repr(prepared), "PreparedMail(<redacted>)")

    async def test_every_non_qualifying_request_returns_none_without_storing_a_code(
        self,
    ) -> None:
        async with self.session_factory() as session:
            ghost = await user_repository.create(
                session, username="ghost", email=None, password_hash=_HASH
            )
            gone = await user_repository.create(
                session,
                username="gone",
                email="gone@example.com",
                password_hash=_HASH,
                is_active=False,
            )
            await session.commit()
        for identifier in (
            "nobody",
            "nobody@example.com",
            "ghost",
            "gone",
            "",
            " ",
            "bad name!",
            "x" * 400,
            "@@",
        ):
            self.assertIsNone(await self._prepare(identifier), identifier)
        async with self.session_factory() as session:
            self.assertIsNone(await mail_pin_repository.get(session, ghost.id))
            self.assertIsNone(await mail_pin_repository.get(session, gone.id))

    async def test_the_mode_must_be_login(self) -> None:
        async with self.session_factory() as session:
            await app_settings_repository.set(session, "mail_pin_mode", "second_factor")
            await session.commit()
        self.assertIsNone(await self._prepare("admin"))

    async def test_verification_returns_the_account_only_for_the_right_code(
        self,
    ) -> None:
        async def verify(identifier: str, code: str):
            async with self.session_factory() as session:
                return await mail_pin_service.verify_login_code_for_identifier(
                    session, identifier, code
                )

        prepared = await self._prepare("admin")
        code = re.search(r"\b(\d{6})\b", prepared.rendered.text).group(1)
        self.assertIsNone(await verify("nobody", code))
        self.assertIsNone(
            await verify("admin", "0" * 6 if code != "0" * 6 else "1" * 6)
        )
        self.assertEqual((await verify("admin@example.com", code)).username, "admin")
        self.assertIsNone(await verify("admin", code))
