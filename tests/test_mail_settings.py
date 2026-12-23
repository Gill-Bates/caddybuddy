#!/usr/bin/env python3
#
# tests/test_mail_settings.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""SMTP settings, the mode switch and outgoing delivery against a real temporary SQLite database."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gillbates_smtp_client import SendResult, SmtpConfigError

from app.config.settings import get_settings
from tests.env_overrides import ModuleEnv, clear_auth_key_caches

_ENV = ModuleEnv()

from app.repositories.app_settings import app_settings_repository
from app.repositories.users import user_repository
from app.services import mail_settings
from app.services.mail_settings import MailSettingsError, SmtpSettings
from app.services.runtime_settings import MailPinMode
from app.utils.mail_templates import render_smtp_test
from tests.db_support import create_test_session_factory
from tests.mail_support import FAILED, SEND_TARGET, UNCERTAIN, FakeSmtp, LogCapture

_HASH = "$2b$12$" + "a" * 53
_PASSWORD = "s3cret-Smtp-Pa55"
_VALID = {
    "host": "smtp.example.com",
    "port": "587",
    "security": "starttls",
    "verify_certificate": True,
    "username": "mailer",
    "password": _PASSWORD,
    "sender_address": "Noreply@Example.com",
    "sender_name": "CaddyBuddy",
}


def tearDownModule() -> None:
    _ENV.restore()
    clear_auth_key_caches()


class _MailSettingsCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        _ENV.apply()
        clear_auth_key_caches()
        self._temp_dir = tempfile.TemporaryDirectory()
        self.session_factory = create_test_session_factory(
            Path(self._temp_dir.name) / "mail.db"
        )

    async def asyncTearDown(self) -> None:
        self.session_factory.close()
        self._temp_dir.cleanup()
        get_settings.cache_clear()
        clear_auth_key_caches()

    async def _save(self, **overrides):
        async with self.session_factory() as session:
            saved = await mail_settings.save_smtp_settings(
                session, **{**_VALID, **overrides}
            )
            await session.commit()
        return saved

    async def _stored(self, key: str) -> str:
        async with self.session_factory() as session:
            return await app_settings_repository.get(session, key)

    async def _test_mail(self, smtp: FakeSmtp):
        with smtp.patch():
            async with self.session_factory() as session:
                outcome = await mail_settings.send_test_mail(
                    session, "admin@example.com"
                )
                await session.commit()
        return outcome

    async def _set_mode(self, mode: MailPinMode) -> int:
        async with self.session_factory() as session:
            cleared = await mail_settings.set_mail_pin_mode(session, mode)
            await session.commit()
        return cleared


class SmtpSettingsValidationTests(_MailSettingsCase):
    async def test_a_valid_form_is_normalized_and_stored(self) -> None:
        saved = await self._save()
        self.assertEqual(
            (saved.host, saved.port, saved.sender_address),
            ("smtp.example.com", 587, "noreply@example.com"),
        )
        async with self.session_factory() as session:
            self.assertEqual(await mail_settings.get_smtp_settings(session), saved)

    async def test_invalid_values_are_rejected_with_a_message(self) -> None:
        cases = {
            "host": ["", "bad host", "-bad.example.com", "a" * 300, "host\nname"],
            "port": ["0", "65536", "abc", ""],
            "security": ["none", ""],
            "sender_address": ["", "not-an-address", "a@b.co\nBcc: x@y.z"],
            "sender_name": ["Evil\r\nBcc: x@y.z", "x" * 101],
            "username": ["u" * 256],
            "password": ["p" * 256, "pass\x00word"],
        }
        for field, values in cases.items():
            for value in values:
                with (
                    self.subTest(field=field, value=value),
                    self.assertRaises(MailSettingsError),
                ):
                    await self._save(**{field: value})
        self.assertEqual(await self._stored("smtp_host"), "")

    async def test_ipv6_literals_are_accepted_as_host(self) -> None:
        self.assertEqual((await self._save(host="2001:db8::1")).host, "2001:db8::1")

    async def test_a_username_needs_a_password_and_a_blank_password_keeps_the_stored_one(
        self,
    ) -> None:
        with self.assertRaisesRegex(MailSettingsError, "password"):
            await self._save(password="")
        await self._save()
        kept = await self._save(password="", port="2525")
        self.assertEqual((kept.password, kept.port), (_PASSWORD, 2525))

    async def test_clearing_the_username_drops_the_stored_password(self) -> None:
        await self._save()
        cleared = await self._save(username="", password="")
        self.assertEqual((cleared.username, cleared.password), ("", ""))
        self.assertEqual(await self._stored("smtp_password"), "")


class SmtpSecretHandlingTests(_MailSettingsCase):
    async def test_the_password_is_stored_as_a_fernet_token_and_never_exposed(
        self,
    ) -> None:
        saved = await self._save()
        token = await self._stored("smtp_password")
        self.assertNotIn(_PASSWORD, token)
        self.assertTrue(token.startswith("gAAAA"))
        view = mail_settings.smtp_settings_view(saved)
        self.assertTrue(view["password_set"])
        self.assertNotIn(_PASSWORD, repr(view))
        self.assertNotIn(_PASSWORD, repr(saved))
        self.assertNotIn(_PASSWORD, str(saved))

    async def test_an_undecryptable_stored_password_reads_as_empty(self) -> None:
        await self._save()
        async with self.session_factory() as session:
            await app_settings_repository.set(session, "smtp_password", "garbage")
            await session.commit()
            self.assertEqual(
                (await mail_settings.get_smtp_settings(session)).password, ""
            )

    async def test_the_password_reaches_no_log_line_and_is_masked_in_the_server_reply(
        self,
    ) -> None:
        await self._save()
        leaky = SendResult(
            ok=False, error=f"535 authentication failed for {_PASSWORD}\r\nbad"
        )
        with LogCapture() as captured:
            outcome = await self._test_mail(FakeSmtp(leaky))
        self.assertNotIn(_PASSWORD, outcome.detail)
        self.assertNotRegex(outcome.detail, r"[\r\n]")
        self.assertFalse([line for line in captured.lines if _PASSWORD in line])


class MailModeRuleTests(_MailSettingsCase):
    async def test_a_mode_needs_a_successful_test_mail_for_the_current_settings(
        self,
    ) -> None:
        await self._save()
        with self.assertRaisesRegex(MailSettingsError, "test email"):
            await self._set_mode(MailPinMode.SECOND_FACTOR)
        self.assertEqual(await self._stored("mail_pin_mode"), "off")
        self.assertTrue((await self._test_mail(FakeSmtp())).ok)
        await self._set_mode(MailPinMode.LOGIN)
        self.assertEqual(await self._stored("mail_pin_mode"), "login")

    async def test_a_changed_delivery_setting_invalidates_the_test_mail_but_the_sender_name_does_not(
        self,
    ) -> None:
        await self._save()
        await self._test_mail(FakeSmtp())
        await self._save(sender_name="Other name")
        await self._set_mode(MailPinMode.SECOND_FACTOR)
        await self._set_mode(MailPinMode.OFF)
        await self._save(host="smtp2.example.com")
        with self.assertRaises(MailSettingsError):
            await self._set_mode(MailPinMode.SECOND_FACTOR)

    async def test_failed_and_uncertain_test_mails_unlock_nothing(self) -> None:
        await self._save()
        for smtp in (FakeSmtp(FAILED), FakeSmtp(UNCERTAIN)):
            outcome = await self._test_mail(smtp)
            self.assertFalse(outcome.ok)
        self.assertEqual(await self._stored("smtp_test_fingerprint"), "")
        with self.assertRaises(MailSettingsError):
            await self._set_mode(MailPinMode.LOGIN)

    async def test_delivery_settings_are_frozen_while_a_mode_is_active(self) -> None:
        await self._save()
        await self._test_mail(FakeSmtp())
        await self._set_mode(MailPinMode.SECOND_FACTOR)
        for change in (
            {"host": "other.example.com"},
            {"port": "25"},
            {"password": "different-Pa55"},
            {"security": "ssl"},
        ):
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(MailSettingsError, "Off"),
            ):
                await self._save(**change)
        self.assertEqual(
            (await self._save(sender_name="New name")).sender_name, "New name"
        )
        self.assertEqual((await self._save(password="")).password, _PASSWORD)

    async def test_leaving_second_factor_clears_every_account_flag(self) -> None:
        await self._save()
        await self._test_mail(FakeSmtp())
        await self._set_mode(MailPinMode.SECOND_FACTOR)
        async with self.session_factory() as session:
            user = await user_repository.create(
                session, username="admin", email="a@example.com", password_hash=_HASH
            )
            await user_repository.enable_mail_pin(session, user)
            await session.commit()
        self.assertEqual(await self._set_mode(MailPinMode.LOGIN), 1)
        async with self.session_factory() as session:
            self.assertFalse(
                (await user_repository.get_by_id(session, user.id)).mail_pin_enabled
            )

    async def test_switching_between_off_and_login_keeps_account_flags_untouched(
        self,
    ) -> None:
        await self._save()
        await self._test_mail(FakeSmtp())
        self.assertEqual(await self._set_mode(MailPinMode.LOGIN), 0)
        self.assertEqual(await self._set_mode(MailPinMode.OFF), 0)

    async def test_an_unknown_stored_mode_counts_as_off(self) -> None:
        async with self.session_factory() as session:
            await app_settings_repository.set(session, "mail_pin_mode", "bogus")
            self.assertIs(
                await mail_settings.get_mail_pin_mode(session), MailPinMode.OFF
            )


class MailDeliveryTests(_MailSettingsCase):
    async def test_the_message_is_built_for_the_recipient_with_the_configured_transport(
        self,
    ) -> None:
        await self._save(security="ssl", port="465", verify_certificate=False)
        smtp = FakeSmtp()
        outcome = await self._test_mail(smtp)
        message, config = smtp.messages[0], smtp.configs[0]
        self.assertTrue(outcome.ok)
        self.assertEqual(message["To"], "admin@example.com")
        self.assertIn("noreply@example.com", message["From"])
        self.assertEqual(message.get_content_type(), "multipart/alternative")
        self.assertEqual(
            (
                config.implicit_tls,
                config.starttls,
                config.validate_certificate,
                config.port,
            ),
            (True, False, False, 465),
        )
        self.assertEqual(
            (config.username, config.password, config.timeout),
            ("mailer", _PASSWORD, 10),
        )

    async def test_incomplete_settings_never_reach_the_network(self) -> None:
        smtp = FakeSmtp()
        outcome = await self._test_mail(smtp)
        self.assertFalse(outcome.sent)
        self.assertEqual(smtp.messages, [])

    async def test_failures_become_outcomes_with_a_fixed_category(self) -> None:
        await self._save()
        expectations = {
            "SMTP authentication failed: (535, b'bad')": "username or password",
            "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed": "certificate",
            "SMTP/connection error (attempt 1/1): [Errno 111] Connection refused": "connect",
            "recipient refused": "recipient",
            "something odd": "did not accept",
        }
        for error, fragment in expectations.items():
            with self.subTest(error=error):
                outcome = await self._test_mail(
                    FakeSmtp(SendResult(ok=False, error=error))
                )
                self.assertFalse(outcome.sent)
                self.assertIn(fragment, outcome.message)

    async def test_exceptions_from_the_client_are_mapped_not_raised(self) -> None:
        await self._save()
        for exception in (
            SmtpConfigError("SMTP requires STARTTLS or implicit TLS."),
            OSError("boom"),
            ValueError("bad"),
        ):
            with (
                self.subTest(exception=type(exception).__name__),
                patch(SEND_TARGET, side_effect=exception),
            ):
                async with self.session_factory() as session:
                    outcome = await mail_settings.send_test_mail(
                        session, "admin@example.com"
                    )
                self.assertFalse(outcome.sent)
                self.assertTrue(outcome.message)

    async def test_a_hanging_server_ends_in_an_uncertain_outcome(self) -> None:
        await self._save()
        with (
            patch.object(mail_settings, "_SEND_DEADLINE_SECONDS", 0.05),
            patch(
                SEND_TARGET, side_effect=lambda *a, **k: __import__("time").sleep(0.3)
            ),
        ):
            async with self.session_factory() as session:
                outcome = await mail_settings.send_test_mail(
                    session, "admin@example.com"
                )
        self.assertTrue(outcome.uncertain)
        self.assertFalse(outcome.ok)

    async def test_the_server_reply_is_truncated_and_stripped_of_control_characters(
        self,
    ) -> None:
        await self._save()
        outcome = await self._test_mail(
            FakeSmtp(SendResult(ok=False, error="x\x1b[31m" + "y" * 500))
        )
        self.assertLessEqual(len(outcome.detail), 200)
        self.assertNotIn("\x1b", outcome.detail)

    async def test_rendered_mail_and_settings_repr_hide_secrets(self) -> None:
        self.assertNotIn("Subject", repr(render_smtp_test()))
        self.assertNotIn("hunter2", repr(SmtpSettings(password="hunter2")))
