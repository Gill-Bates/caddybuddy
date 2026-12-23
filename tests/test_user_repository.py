#!/usr/bin/env python3
#
# tests/test_user_repository.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app.services.auth as auth_module
from app.repositories.users import DuplicateUserError, UserRepository
from tests.db_support import create_test_session_factory

VALID_BCRYPT_HASH = "$2b$12$" + "a" * 53
SECOND_BCRYPT_HASH = "$2b$12$" + "b" * 53


class UserRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_normalizes_username_and_email(self) -> None:
        session = SimpleNamespace(write=AsyncMock(side_effect=lambda _function, instance: instance))
        repository = UserRepository()

        user = await repository.create(
            session,
            username="  Admin  ",
            email="  USER@Example.COM  ",
            password_hash=VALID_BCRYPT_HASH,
            role="admin",
        )

        self.assertEqual(user.username, "Admin")
        self.assertEqual(user.email, "user@example.com")
        session.write.assert_awaited_once()

    async def test_create_rejects_blank_username(self) -> None:
        session = SimpleNamespace(write=AsyncMock(side_effect=lambda _function, instance: instance))
        repository = UserRepository()

        with self.assertRaisesRegex(ValueError, "Username must not be empty"):
            await repository.create(
                session,
                username="   ",
                email=None,
                password_hash=VALID_BCRYPT_HASH,
            )

        session.write.assert_not_awaited()

    async def test_update_last_login_requires_timezone_aware_datetime(self) -> None:
        session = SimpleNamespace(write=AsyncMock(side_effect=lambda _function, instance: instance))
        repository = UserRepository()
        user = SimpleNamespace(last_login=None)

        with self.assertRaisesRegex(ValueError, "last_login must be timezone-aware"):
            await repository.update_last_login(session, user, datetime.now(UTC).replace(tzinfo=None))

        session.write.assert_not_awaited()

    async def test_exists_any_returns_true_when_user_row_exists(self) -> None:
        session = SimpleNamespace(read=AsyncMock(return_value=1))
        repository = UserRepository()

        self.assertTrue(await repository.exists_any(session))

    async def test_create_rejects_non_bcrypt_password_hash(self) -> None:
        session = SimpleNamespace(write=AsyncMock(side_effect=lambda _function, instance: instance))
        repository = UserRepository()

        with self.assertRaisesRegex(ValueError, "password_hash must be a bcrypt hash"):
            await repository.create(
                session,
                username="Admin",
                email="admin@example.com",
                password_hash="not-a-bcrypt-hash",
            )

        session.write.assert_not_awaited()

    async def test_update_password_requires_bcrypt_hash(self) -> None:
        session = SimpleNamespace(write=AsyncMock(side_effect=lambda _function, instance: instance))
        repository = UserRepository()
        user = SimpleNamespace(password_hash=VALID_BCRYPT_HASH)

        with self.assertRaisesRegex(ValueError, "password_hash must be a bcrypt hash"):
            await repository.update_password(session, user, "broken-hash")

        self.assertEqual(user.password_hash, VALID_BCRYPT_HASH)
        session.write.assert_not_awaited()


class AuthBootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_ensure_default_admin_uses_exists_any_short_circuit(self) -> None:
        session = object()

        with (
            patch.object(auth_module.user_repository, "exists_any", new=AsyncMock(return_value=True)) as exists_any,
            patch.object(auth_module.user_repository, "create", new=AsyncMock()) as create,
        ):
            created = await auth_module.auth_service.ensure_default_admin(
                session,
                username="admin",
                password="StrongAdminPassword-123!",
                email="admin@example.com",
            )

        self.assertIsNone(created)
        exists_any.assert_awaited_once_with(session)
        create.assert_not_awaited()

    async def test_update_last_login_accepts_aware_datetime(self) -> None:
        session = SimpleNamespace(write=AsyncMock(side_effect=lambda _function, instance: instance))
        repository = UserRepository()
        aware_when = datetime.now(UTC)
        user = SimpleNamespace(last_login=None)

        updated = await repository.update_last_login(session, user, aware_when)

        self.assertIs(updated, user)
        self.assertEqual(user.last_login, aware_when)
        session.write.assert_awaited_once()


class UserRepositoryIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        database_path = Path(self._temp_dir.name) / "users.db"
        self.session_factory = create_test_session_factory(database_path)

    async def asyncTearDown(self) -> None:
        self.session_factory.close()
        self._temp_dir.cleanup()

    async def test_create_enforces_case_insensitive_username_uniqueness(self) -> None:
        repository = UserRepository()

        async with self.session_factory() as session:
            await repository.create(
                session,
                username="Admin",
                email="admin@example.com",
                password_hash=VALID_BCRYPT_HASH,
            )
            await session.commit()

            with self.assertRaises(DuplicateUserError):
                await repository.create(
                    session,
                    username="admin",
                    email="other@example.com",
                    password_hash=SECOND_BCRYPT_HASH,
                )
            await session.rollback()

    async def test_get_by_username_finds_user_case_insensitively(self) -> None:
        repository = UserRepository()

        async with self.session_factory() as session:
            await repository.create(
                session,
                username="Admin",
                email="admin@example.com",
                password_hash=VALID_BCRYPT_HASH,
            )
            await session.commit()

        async with self.session_factory() as session:
            user = await repository.get_by_username(session, "  admin  ")

        self.assertIsNotNone(user)
        self.assertEqual(user.username, "Admin")


    async def _admin(self, session, **kwargs):
        user = await UserRepository().create(
            session,
            username=kwargs.pop("username", "admin"),
            email=kwargs.pop("email", "admin@example.com"),
            password_hash=VALID_BCRYPT_HASH,
            **kwargs,
        )
        await session.commit()
        return user
    async def test_get_by_email_normalizes_and_ignores_unknown_values(self) -> None:
        repository = UserRepository()
        async with self.session_factory() as session:
            await self._admin(session)
            self.assertEqual((await repository.get_by_email(session, "  ADMIN@Example.com ")).username, "admin")
            self.assertIsNone(await repository.get_by_email(session, "nobody@example.com"))
            self.assertIsNone(await repository.get_by_email(session, "   "))
    async def test_mail_pin_and_totp_exclude_each_other_in_both_directions(self) -> None:
        repository = UserRepository()
        async with self.session_factory() as session:
            user = await self._admin(session)
            self.assertTrue(await repository.enable_mail_pin(session, user))
            self.assertFalse(await repository.enable_mail_pin(session, user))
            self.assertFalse(await repository.start_otp_enrollment(session, user, "encrypted"))
            self.assertFalse(
                await repository.confirm_otp_enrollment(session, user, encrypted_secret="encrypted", recovery_codes="r", counter=1)
            )
            self.assertTrue(await repository.disable_mail_pin(session, user))
            self.assertTrue(await repository.start_otp_enrollment(session, user, "encrypted"))
            self.assertTrue(
                await repository.confirm_otp_enrollment(session, user, encrypted_secret="encrypted", recovery_codes="r", counter=1)
            )
            self.assertFalse(await repository.enable_mail_pin(session, user))
            await session.commit()
        async with self.session_factory() as session:
            stored = await repository.get_by_id(session, user.id)
        self.assertTrue(stored.otp_enabled)
        self.assertFalse(stored.mail_pin_enabled)
    async def test_enable_mail_pin_drops_an_unconfirmed_totp_secret(self) -> None:
        repository = UserRepository()
        async with self.session_factory() as session:
            user = await self._admin(session)
            await repository.start_otp_enrollment(session, user, "pending-secret")
            self.assertTrue(await repository.enable_mail_pin(session, user))
            await session.commit()
        async with self.session_factory() as session:
            stored = await repository.get_by_id(session, user.id)
        self.assertIsNone(stored.otp_secret)
        self.assertTrue(stored.mail_pin_enabled)
    async def test_set_email_clears_mail_pin_and_rejects_a_taken_address(self) -> None:
        repository = UserRepository()
        async with self.session_factory() as session:
            first = await self._admin(session)
            other = await self._admin(session, username="other", email="other@example.com")
            await repository.enable_mail_pin(session, first)
            self.assertTrue(await repository.set_email(session, first, " New@Example.com "))
            self.assertEqual((first.email, first.mail_pin_enabled), ("new@example.com", False))
            with self.assertRaises(DuplicateUserError):
                await repository.set_email(session, other, "new@example.com")
            with self.assertRaises(ValueError):
                await repository.set_email(session, other, "not-an-address")
            await session.rollback()
    async def test_clear_mail_pin_for_all_resets_every_account(self) -> None:
        repository = UserRepository()
        async with self.session_factory() as session:
            first = await self._admin(session)
            second = await self._admin(session, username="other", email="other@example.com")
            await repository.enable_mail_pin(session, first)
            await repository.enable_mail_pin(session, second)
            self.assertEqual(await repository.clear_mail_pin_for_all(session), 2)
            await session.commit()
        async with self.session_factory() as session:
            self.assertFalse((await repository.get_by_id(session, first.id)).mail_pin_enabled)
            self.assertFalse((await repository.get_by_id(session, second.id)).mail_pin_enabled)
if __name__ == "__main__":
    unittest.main()