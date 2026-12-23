#!/usr/bin/env python3
#
# tests/test_database_session.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gillbates_sqlite_toolkit.migrations import UnsupportedRuntimeError

import app.database.session as session_module
from app.database.queries import fetch_value
from app.database.schema import TABLE_DDL


class _SessionModuleStateMixin:
    def tearDown(self) -> None:
        session_module._session_factory = None


def _connection_with(*statements: str) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    for statement in statements:
        connection.execute(statement)
    return connection


def _tables(connection: sqlite3.Connection) -> set[str]:
    return session_module._read_table_names(connection)


class DatabaseRuntimeCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_initialization_refuses_an_sqlite_below_the_minimum(self) -> None:
        with (
            patch.object(sqlite3, "sqlite_version_info", (3, 46, 0)),
            self.assertRaisesRegex(UnsupportedRuntimeError, r"3\.46\.1"),
        ):
            await session_module.init_database()


class DatabaseSessionLazyInitTests(_SessionModuleStateMixin, unittest.TestCase):
    def _run_workers(self, count: int, worker) -> None:
        errors: list[BaseException] = []

        def guarded_worker() -> None:
            try:
                worker()
            except BaseException as exc:  # noqa: BLE001 -- must capture any worker-thread failure to re-raise on the main thread
                errors.append(exc)

        threads = [threading.Thread(target=guarded_worker) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
        if any(thread.is_alive() for thread in threads):
            raise AssertionError("worker thread did not finish within timeout")
        if errors:
            raise AssertionError("worker thread failed") from errors[0]

    def test_get_session_factory_creates_single_instance_under_contention(self) -> None:
        barrier = threading.Barrier(4)
        created: list[object] = []
        returned: list[object] = []

        def fake_resolve(_settings) -> None:
            factory_path = None
            created.append(factory_path)
            return factory_path

        def worker() -> None:
            barrier.wait()
            returned.append(session_module.get_session_factory())

        with (
            patch.object(session_module, "get_settings", return_value=SimpleNamespace()),
            patch.object(session_module, "_resolve_database_path", side_effect=fake_resolve),
        ):
            self._run_workers(4, worker)

        self.assertEqual(len(created), 1)
        self.assertEqual(len({id(factory) for factory in returned}), 1)

    def test_resolve_database_path_keeps_database_inside_data_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            settings = SimpleNamespace(
                database_url="sqlite:///data/caddybuddy.db", base_dir=root, data_dir=root / "data"
            )
            resolved = session_module._resolve_database_path(settings)
        self.assertEqual(resolved, (root / "data" / "caddybuddy.db").resolve())

    def test_resolve_database_path_rejects_database_outside_data_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            settings = SimpleNamespace(database_url="sqlite:///other/x.db", base_dir=root, data_dir=root / "data")
            with self.assertRaisesRegex(RuntimeError, "must be inside data directory"):
                session_module._resolve_database_path(settings)

    def test_resolve_database_path_rejects_other_url_schemes(self) -> None:
        settings = SimpleNamespace(database_url="postgresql://localhost/db", base_dir=Path("/x"), data_dir=Path("/x"))
        with self.assertRaisesRegex(RuntimeError, "sqlite:///"):
            session_module._resolve_database_path(settings)

    def test_resolve_database_path_treats_empty_path_as_memory(self) -> None:
        settings = SimpleNamespace(database_url="sqlite:///:memory:", base_dir=Path("/x"), data_dir=Path("/x"))
        self.assertIsNone(session_module._resolve_database_path(settings))


class DatabaseSessionInitTests(_SessionModuleStateMixin, unittest.IsolatedAsyncioTestCase):
    async def test_init_database_keeps_memory_schema_available_across_sessions(self) -> None:
        with (
            patch.object(session_module, "get_settings", return_value=SimpleNamespace()),
            patch.object(session_module, "_resolve_database_path", return_value=None),
        ):
            await session_module.init_database()
            async with session_module.get_session_factory()() as session:
                tables = await session.read(_tables)
            async with session_module.get_session_factory()() as session:
                count = await session.read(fetch_value, "SELECT count(*) FROM users")
        self.assertEqual(tables, set(TABLE_DDL))
        self.assertEqual(count, 0)

    async def test_init_database_uses_process_lock_for_file_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "caddybuddy.db"
            execution_order: list[str] = []
            with (
                patch.object(session_module, "get_settings", return_value=SimpleNamespace()),
                patch.object(session_module, "_resolve_database_path", return_value=database_path),
                patch.object(
                    session_module,
                    "_initialize_database",
                    side_effect=lambda _path: execution_order.append("init"),
                ),
                patch.object(
                    session_module,
                    "_acquire_sqlite_init_lock",
                    side_effect=lambda _lock_file: execution_order.append("acquire"),
                ),
                patch.object(
                    session_module,
                    "_release_sqlite_init_lock",
                    side_effect=lambda _lock_file: execution_order.append("release"),
                ),
            ):
                await session_module.init_database()
            self.assertTrue(session_module._sqlite_init_lock_path(database_path).exists())
        self.assertEqual(execution_order, ["acquire", "init", "release"])

    async def test_init_database_creates_wal_database_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "caddybuddy.db"
            with (
                patch.object(session_module, "get_settings", return_value=SimpleNamespace()),
                patch.object(session_module, "_resolve_database_path", return_value=database_path),
            ):
                await session_module.init_database()
                await session_module.init_database()
                async with session_module.get_session_factory()() as session:
                    mode = await session.read(fetch_value, "PRAGMA journal_mode")
                    foreign_keys = await session.read(fetch_value, "PRAGMA foreign_keys")
                    tables = await session.read(_tables)
                await session_module.dispose_database()
        self.assertEqual(mode, "wal")
        self.assertEqual(foreign_keys, 1)
        self.assertEqual(tables, set(TABLE_DDL))

    async def test_session_discards_uncommitted_writes_on_close(self) -> None:
        with (
            patch.object(session_module, "get_settings", return_value=SimpleNamespace()),
            patch.object(session_module, "_resolve_database_path", return_value=None),
        ):
            await session_module.init_database()
            insert = "INSERT INTO caddybuddy_state (key, value, updated_at) VALUES ('k', 'v', '2026-01-01T00:00:00+00:00')"
            async with session_module.get_session_factory()() as session:
                await session.write(lambda connection: connection.execute(insert))
                self.assertTrue(session.is_active)
            async with session_module.get_session_factory()() as session:
                count = await session.read(fetch_value, "SELECT count(*) FROM caddybuddy_state")
        self.assertEqual(count, 0)

    async def test_savepoint_rolls_back_only_the_failed_block(self) -> None:
        with (
            patch.object(session_module, "get_settings", return_value=SimpleNamespace()),
            patch.object(session_module, "_resolve_database_path", return_value=None),
        ):
            await session_module.init_database()
            insert = "INSERT INTO caddybuddy_state (key, value, updated_at) VALUES ('{}', 'v', '2026-01-01T00:00:00+00:00')"
            async with session_module.get_session_factory()() as session:
                await session.write(lambda connection: connection.execute(insert.format("kept")))
                with self.assertRaises(RuntimeError):
                    async with session.savepoint():
                        await session.write(lambda connection: connection.execute(insert.format("dropped")))
                        raise RuntimeError("boom")
                await session.commit()
                keys = await session.read(
                    lambda connection: [row[0] for row in connection.execute("SELECT key FROM caddybuddy_state")]
                )
        self.assertEqual(keys, ["kept"])

    async def test_dispose_database_resets_lazy_state(self) -> None:
        with (
            patch.object(session_module, "get_settings", return_value=SimpleNamespace()),
            patch.object(session_module, "_resolve_database_path", return_value=None),
        ):
            first = session_module.get_session_factory()
            await session_module.dispose_database()
            self.assertIsNone(session_module._session_factory)
            self.assertIsNot(session_module.get_session_factory(), first)

    async def test_failed_commit_keeps_transaction_available_for_rollback(self) -> None:
        connection = sqlite3.connect(
            ":memory:", isolation_level=None, check_same_thread=False
        )
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id) "
            "DEFERRABLE INITIALLY DEFERRED)"
        )
        session = session_module.DbSession(connection, owns_connection=False)
        try:
            await session.write(
                lambda db: db.execute("INSERT INTO child VALUES (7)").close()
            )
            with self.assertRaises(sqlite3.IntegrityError):
                await session.commit()
            self.assertTrue(session.is_active)
            await session.rollback()
            self.assertFalse(session.is_active)
            self.assertFalse(connection.in_transaction)
            self.assertEqual(
                connection.execute("SELECT count(*) FROM child").fetchone()[0], 0
            )
        finally:
            await session.close()
            connection.close()

    async def test_dispose_database_is_noop_without_factory(self) -> None:
        session_module._session_factory = None
        await session_module.dispose_database()
        self.assertIsNone(session_module._session_factory)


class DatabaseSessionMigrationTests(_SessionModuleStateMixin, unittest.TestCase):
    def _full_schema_without(self, *missing: str) -> sqlite3.Connection:
        connection = _connection_with()
        for table_name, statements in TABLE_DDL.items():
            if table_name not in missing:
                for statement in statements:
                    connection.execute(statement)
        return connection

    def test_apply_known_table_migrations_creates_missing_tables(self) -> None:
        missing = (
            "app_settings",
            "caddybuddy_state",
            "caddyfile_snapshots",
            "caddy_config_versions",
            "caddy_sync_events",
            "passkeys",
            "passkey_challenges",
            "mail_pin_challenges",
            "ssllabs_targets",
            "ssllabs_scans",
            "ssllabs_rank_history",
        )
        connection = self._full_schema_without(*missing)
        migrated = session_module._apply_known_table_migrations(connection, _tables(connection))
        self.assertTrue(migrated)
        self.assertEqual(_tables(connection), set(TABLE_DDL))
        self.assertFalse(session_module._apply_known_table_migrations(connection, _tables(connection)))

    def test_apply_known_schema_migrations_adds_caddy_sites_columns(self) -> None:
        connection = _connection_with(
            "CREATE TABLE caddy_sites (id INTEGER PRIMARY KEY, domain TEXT NOT NULL, created_at TEXT, updated_at TEXT)",
            "INSERT INTO caddy_sites (id, domain) VALUES (1, 'a.example.com, www.a.example.com')",
        )
        columns = session_module._read_table_columns(connection)
        self.assertTrue(session_module._apply_known_schema_migrations(connection, columns))
        row = connection.execute(
            "SELECT site_name, upstream_url, enabled, maintenance_mode, caddy_directives FROM caddy_sites"
        ).fetchone()
        self.assertEqual(row["site_name"], "a.example.com")
        self.assertEqual(row["upstream_url"], "http://placeholder.invalid")
        self.assertEqual(row["enabled"], 0)
        self.assertEqual(row["maintenance_mode"], 0)
        self.assertIsNone(row["caddy_directives"])

    def test_apply_known_schema_migrations_adds_otp_user_columns(self) -> None:
        connection = _connection_with("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
        columns = session_module._read_table_columns(connection)
        self.assertTrue(session_module._apply_known_schema_migrations(connection, columns))
        self.assertTrue(
            {"otp_secret", "otp_enabled", "otp_recovery_codes", "otp_last_verified_counter", "mail_pin_enabled"}
            <= session_module._read_table_columns(connection)["users"]
        )
    def test_existing_database_without_mail_pin_is_repaired_and_validates(self) -> None:
        connection = self._full_schema_without("mail_pin_challenges", "users")
        connection.execute(
            "CREATE TABLE users (id INTEGER NOT NULL, username VARCHAR(50) COLLATE \"NOCASE\" NOT NULL, "
            "email VARCHAR(255), password_hash VARCHAR(512) NOT NULL, role VARCHAR(20) NOT NULL, "
            "is_active BOOLEAN NOT NULL, last_login VARCHAR(32), otp_secret TEXT, otp_enabled BOOLEAN NOT NULL, "
            "otp_recovery_codes TEXT, otp_last_verified_counter INTEGER, created_at VARCHAR(32) NOT NULL, "
            "updated_at VARCHAR(32) NOT NULL, PRIMARY KEY (id), CONSTRAINT ck_users_role CHECK (role IN ('user', 'admin')))"
        )
        connection.execute("CREATE UNIQUE INDEX ix_users_username ON users (username)")
        connection.execute("CREATE UNIQUE INDEX ix_users_email ON users (email)")
        connection.execute(
            "INSERT INTO users VALUES (1, 'admin', NULL, 'h', 'admin', 1, NULL, NULL, 0, NULL, NULL, 't', 't')"
        )
        session_module._validate_existing_schema(connection, _tables(connection), session_module._reference_schema())
        self.assertEqual(connection.execute("SELECT mail_pin_enabled FROM users").fetchone()[0], 0)
        self.assertIn("mail_pin_challenges", _tables(connection))
    def test_apply_known_schema_migrations_disables_unsupported_ssllabs_schedules(self) -> None:
        connection = _connection_with(
            "CREATE TABLE ssllabs_targets (id INTEGER PRIMARY KEY, schedule_frequency TEXT)",
            "INSERT INTO ssllabs_targets VALUES (1, 'daily'), (2, 'weekly'), (3, NULL)",
        )
        columns = session_module._read_table_columns(connection)
        self.assertTrue(session_module._apply_known_schema_migrations(connection, columns))
        values = [row[0] for row in connection.execute("SELECT schedule_frequency FROM ssllabs_targets ORDER BY id")]
        self.assertEqual(values, [None, "weekly", None])

    def test_apply_known_schema_migrations_repairs_empty_upstream_url_values(self) -> None:
        connection = _connection_with(
            "CREATE TABLE caddy_sites (id INTEGER PRIMARY KEY, site_name TEXT NOT NULL, domain TEXT NOT NULL, "
            "upstream_url TEXT NOT NULL, caddy_directives TEXT, enabled INTEGER NOT NULL, "
            "maintenance_mode INTEGER NOT NULL)",
            "INSERT INTO caddy_sites VALUES (1, 'A', 'a.example.com', '', NULL, 1, 0)",
        )
        columns = session_module._read_table_columns(connection)
        self.assertTrue(session_module._apply_known_schema_migrations(connection, columns))
        self.assertEqual(
            connection.execute("SELECT upstream_url FROM caddy_sites").fetchone()[0],
            "http://placeholder.invalid",
        )

    def test_apply_known_schema_migrations_marks_existing_installation_as_onboarded(self) -> None:
        connection = self._full_schema_without()
        connection.execute(
            "INSERT INTO caddy_sites (site_name, domain, upstream_url, enabled, maintenance_mode, created_at, updated_at) "
            "VALUES ('A', 'a.example.com', 'http://a', 1, 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
        )
        columns = session_module._read_table_columns(connection)
        self.assertTrue(session_module._apply_known_schema_migrations(connection, columns))
        value = connection.execute(
            "SELECT value FROM caddybuddy_state WHERE key = 'caddy_onboarding_wizard'"
        ).fetchone()[0]
        self.assertIn('"status":"completed"', value)

    def test_apply_known_schema_migrations_skips_onboarding_state_for_empty_factory_default(self) -> None:
        connection = self._full_schema_without()
        columns = session_module._read_table_columns(connection)
        self.assertFalse(session_module._apply_known_schema_migrations(connection, columns))
        self.assertEqual(connection.execute("SELECT count(*) FROM caddybuddy_state").fetchone()[0], 0)

    def test_apply_known_schema_migrations_rebuilds_app_settings_for_new_allowed_key(self) -> None:
        connection = _connection_with(
            'CREATE TABLE app_settings (id INTEGER NOT NULL, "key" VARCHAR(64) NOT NULL, value TEXT NOT NULL, '
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (id), "
            "CONSTRAINT ck_app_settings_key CHECK (key IN ('caddy_api_url', 'caddyfile_path', 'rate_limit_enabled')))",
            "INSERT INTO app_settings VALUES (1, 'caddy_api_url', 'http://x', 't', 't')",
        )
        columns = session_module._read_table_columns(connection)
        self.assertTrue(session_module._apply_known_schema_migrations(connection, columns))
        connection.execute(
            "INSERT INTO app_settings (\"key\", value, created_at, updated_at) VALUES ('ssllabs_email', 'a@b.de', 't', 't')"
        )
        stored = connection.execute("SELECT value FROM app_settings WHERE \"key\" = 'caddy_api_url'").fetchone()[0]
        self.assertEqual(stored, "http://x")
        self.assertEqual({row[1] for row in connection.execute("PRAGMA index_list('app_settings')")}, {"ix_app_settings_key"})

    def test_app_settings_allows_current_keys_detects_all_keys(self) -> None:
        sql = "CREATE TABLE app_settings (key TEXT CHECK (key IN ({})))".format(
            ", ".join(f"'{key}'" for key in session_module._APP_SETTING_KEYS)
        )
        self.assertTrue(session_module._app_settings_allows_current_keys(sql))

    def test_app_settings_allows_current_keys_requires_every_key(self) -> None:
        for missing in session_module._APP_SETTING_KEYS:
            with self.subTest(missing=missing):
                keys = [key for key in session_module._APP_SETTING_KEYS if key != missing]
                sql = "CREATE TABLE app_settings (key TEXT CHECK (key IN ({})))".format(
                    ", ".join(f"'{key}'" for key in keys)
                )
                self.assertFalse(session_module._app_settings_allows_current_keys(sql))

    def test_read_unique_constraints_includes_unique_indexes(self) -> None:
        connection = _connection_with(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, a TEXT, b TEXT, c TEXT, UNIQUE (a, b))",
            "CREATE UNIQUE INDEX ix_t_c ON t (c)",
        )
        self.assertEqual(session_module._read_unique_constraints(connection)["t"], {("a", "b"), ("c",)})

    def test_validation_reports_missing_columns_and_recreates_missing_indexes(self) -> None:
        connection = self._full_schema_without()
        connection.execute("DROP INDEX ix_users_email")
        session_module._validate_existing_schema(connection, _tables(connection), session_module._reference_schema())
        self.assertIn("ix_users_email", {row[1] for row in connection.execute("PRAGMA index_list('users')")})

        connection.execute("ALTER TABLE passkeys DROP COLUMN transports")
        with self.assertRaisesRegex(RuntimeError, r"missing columns: passkeys\.transports"):
            session_module._validate_existing_schema(connection, _tables(connection), session_module._reference_schema())

    def test_initialize_schema_matches_reference_for_new_database(self) -> None:
        connection = _connection_with()
        session_module._initialize_schema(connection, None)
        self.assertEqual(_tables(connection), set(TABLE_DDL))


if __name__ == "__main__":
    unittest.main()
