#!/usr/bin/env python3
#
# app/database/session.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from gillbates_sqlite_toolkit import connect
from gillbates_sqlite_toolkit.migrations.session import check_runtime

from app.config.settings import Settings, get_settings
from app.database.schema import TABLE_DDL
from app.models.entities import _APP_SETTING_KEYS, _sql_string_list
from app.schemas.ssllabs import SSLLABS_SCHEDULE_FREQUENCIES

logger = logging.getLogger(__name__)

_BUSY_TIMEOUT_MS = 30_000
_SQLITE_URL_RE = re.compile(r"^sqlite:///(?P<path>.*)$")
_MEMORY_PATHS = {"", ":memory:"}
_lazy_init_lock = threading.RLock()
_session_factory: SessionFactory | None = None


class DbSession:
    """One request-scoped SQLite connection with explicit transaction control.

    Blocking sqlite3 calls run on a worker thread through ``asyncio.to_thread``,
    so the event loop is never blocked. Reads run outside a transaction; the
    first write opens ``BEGIN IMMEDIATE`` and keeps it until ``commit`` or
    ``rollback``, so a read-modify-write unit never upgrades a stale snapshot.
    """

    def __init__(self, connection: sqlite3.Connection, *, owns_connection: bool = True) -> None:
        self._connection = connection
        self._owns_connection = owns_connection
        self._in_transaction = False
        self._savepoint_counter = 0

    @property
    def is_active(self) -> bool:
        return self._in_transaction

    async def read(self, function: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(function, self._connection, *args, **kwargs)

    async def write(self, function: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(self._write, function, args, kwargs)

    def _write(self, function: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        self._begin()
        return function(self._connection, *args, **kwargs)

    def _begin(self) -> None:
        if not self._in_transaction:
            self._connection.execute("BEGIN IMMEDIATE")
            self._in_transaction = True

    async def commit(self) -> None:
        await asyncio.to_thread(self._finish, "COMMIT")

    async def rollback(self) -> None:
        await asyncio.to_thread(self._finish, "ROLLBACK")

    def _finish(self, statement: str) -> None:
        if self._in_transaction:
            try:
                self._connection.execute(statement)
            finally:
                self._in_transaction = self._connection.in_transaction

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        """Run a block inside a SAVEPOINT that is rolled back when the block raises."""
        self._savepoint_counter += 1
        name = f"cb_sp_{self._savepoint_counter}"
        await asyncio.to_thread(self._savepoint_statement, f"SAVEPOINT {name}", begin=True)
        try:
            yield
        except BaseException:
            await asyncio.to_thread(self._savepoint_statement, f"ROLLBACK TO {name}")
            await asyncio.to_thread(self._savepoint_statement, f"RELEASE {name}")
            raise
        else:
            await asyncio.to_thread(self._savepoint_statement, f"RELEASE {name}")

    def _savepoint_statement(self, statement: str, *, begin: bool = False) -> None:
        if begin:
            self._begin()
        self._connection.execute(statement)

    async def close(self) -> None:
        """Discard uncommitted work and release the connection."""
        await asyncio.to_thread(self._close)

    def _close(self) -> None:
        try:
            self._finish("ROLLBACK")
        finally:
            if self._owns_connection:
                self._connection.close()


class SessionFactory:
    """Opens request-scoped sessions on the configured database."""

    def __init__(self, database_path: Path | None) -> None:
        self._database_path = database_path
        self._memory_connection: sqlite3.Connection | None = None

    @property
    def database_path(self) -> Path | None:
        return self._database_path

    def open_connection(self) -> sqlite3.Connection:
        if self._database_path is None:
            with _lazy_init_lock:
                if self._memory_connection is None:
                    self._memory_connection = connect(":memory:", busy_timeout_ms=_BUSY_TIMEOUT_MS)
                return self._memory_connection
        return connect(
            self._database_path,
            busy_timeout_ms=_BUSY_TIMEOUT_MS,
            synchronous="NORMAL",
            path_policy="warn",
        )

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[DbSession]:
        connection = await asyncio.to_thread(self.open_connection)
        session = DbSession(connection, owns_connection=self._database_path is not None)
        try:
            yield session
        finally:
            await session.close()

    def close(self) -> None:
        if self._memory_connection is not None:
            self._memory_connection.close()
            self._memory_connection = None


def _resolve_database_path(settings: Settings) -> Path | None:
    """Return the database file constrained to data/, or None for an in-memory database."""
    match = _SQLITE_URL_RE.fullmatch(settings.database_url)
    if match is None:
        raise RuntimeError("DATABASE_URL must be a sqlite:/// URL")
    raw_path = match.group("path")
    if raw_path in _MEMORY_PATHS:
        return None

    database_path = Path(raw_path)
    if not database_path.is_absolute():
        database_path = settings.base_dir / database_path

    resolved_database_path = database_path.resolve()
    allowed_root = settings.data_dir.resolve()
    if resolved_database_path != allowed_root and allowed_root not in resolved_database_path.parents:
        raise RuntimeError(f"SQLite database path must be inside data directory: {allowed_root}")
    return resolved_database_path


def get_session_factory() -> SessionFactory:
    """Return the lazily initialized session factory (process-local, re-entrant lock)."""
    global _session_factory
    if _session_factory is None:
        with _lazy_init_lock:
            if _session_factory is None:
                _session_factory = SessionFactory(_resolve_database_path(get_settings()))
    assert _session_factory is not None
    return _session_factory


async def get_db_session() -> AsyncIterator[DbSession]:
    """Yield a database session.

    The caller owns transaction boundaries and must explicitly commit or roll
    back. Uncommitted changes are discarded when the session is closed at
    dependency teardown.
    """
    async with get_session_factory()() as session:
        yield session


@lru_cache(maxsize=1)
def _reference_schema() -> _ReferenceSchema:
    """Build the expected schema in memory from the DDL statements."""
    connection = sqlite3.connect(":memory:")
    try:
        for statements in TABLE_DDL.values():
            for statement in statements:
                connection.execute(statement)
        columns = _read_table_columns(connection)
        constraints = _read_unique_constraints(connection, constraint_origin_only=True)
        index_sql = {
            name: sql
            for name, sql in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
            )
        }
        index_tables = {
            table: {
                row[1]
                for row in connection.execute(f'PRAGMA index_list("{table}")')
                if row[3] == "c"
            }
            for table in columns
        }
    finally:
        connection.close()
    return _ReferenceSchema(columns, constraints, index_sql, index_tables)


class _ReferenceSchema:
    def __init__(
        self,
        columns: dict[str, set[str]],
        unique_constraints: dict[str, set[tuple[str, ...]]],
        index_sql: dict[str, str],
        index_names: dict[str, set[str]],
    ) -> None:
        self.columns = columns
        self.unique_constraints = unique_constraints
        self.index_sql = index_sql
        self.index_names = index_names


def _read_table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    return {row[0] for row in rows}


def _read_table_columns(connection: sqlite3.Connection) -> dict[str, set[str]]:
    return {
        table: {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
        for table in _read_table_names(connection)
    }


def _read_unique_constraints(
    connection: sqlite3.Connection,
    *,
    constraint_origin_only: bool = False,
) -> dict[str, set[tuple[str, ...]]]:
    """Return unique constraints (and, unless restricted, unique indexes) as column tuples."""
    result: dict[str, set[tuple[str, ...]]] = {}
    for table in _read_table_names(connection):
        found: set[tuple[str, ...]] = set()
        for row in connection.execute(f'PRAGMA index_list("{table}")').fetchall():
            name, unique, origin = row[1], row[2], row[3]
            if not unique or origin == "pk" or (constraint_origin_only and origin != "u"):
                continue
            columns = tuple(info[2] for info in connection.execute(f'PRAGMA index_info("{name}")') if info[2])
            if columns:
                found.add(columns)
        result[table] = found
    return result


def _read_index_names(connection: sqlite3.Connection) -> dict[str, set[str]]:
    return {
        table: {row[1] for row in connection.execute(f'PRAGMA index_list("{table}")') if row[3] == "c"}
        for table in _read_table_names(connection)
    }


def _sqlite_backup_table_name(base_name: str) -> str:
    """Return a per-process backup table name for SQLite rebuild migrations."""
    if re.fullmatch(r"[a-z0-9_]+", base_name) is None:
        raise ValueError(f"Invalid SQLite backup table base name: {base_name}")
    return f"{base_name}_backup_{os.getpid()}_{threading.get_ident()}"


def _app_settings_allows_current_keys(table_sql: str) -> bool:
    """Return True when the current app_settings DDL already allows every known key.

    New keys are appended to the ``key`` CHECK constraint over time. When an existing
    database predates a key, its DDL omits the literal and the table must be rebuilt so
    inserts of that key are not rejected.
    """
    normalized_sql = re.sub(r"\s+", " ", table_sql.lower()).strip()
    for key in _APP_SETTING_KEYS:
        lowered = key.lower()
        if f"'{lowered}'" not in normalized_sql and f'"{lowered}"' not in normalized_sql:
            return False
    return True


def _create_table(connection: sqlite3.Connection, table_name: str) -> None:
    for statement in TABLE_DDL[table_name]:
        connection.execute(statement)


def _execute_sqlite_repair(connection: sqlite3.Connection, statement: str, *, log_message: str) -> bool:
    """Run a data repair statement and report whether it changed any rows."""
    rowcount = connection.execute(statement).rowcount
    if rowcount <= 0:
        return False
    suffix = "" if rowcount == 1 else "s"
    logger.info("%s (%s row%s)", log_message, rowcount, suffix)
    return True


def _apply_known_table_migrations(connection: sqlite3.Connection, existing_tables: set[str]) -> bool:
    """Create newly required tables for existing databases."""
    migrated = False
    for table_name in (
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
    ):
        if table_name in existing_tables:
            continue
        logger.info("Creating missing table during database init: %s", table_name)
        _create_table(connection, table_name)
        migrated = True
    return migrated


def _apply_known_schema_migrations(
    connection: sqlite3.Connection,
    existing_columns: dict[str, set[str]],
) -> bool:
    """Apply narrow SQLite compatibility migrations before strict schema validation."""
    migrated = False

    if existing_columns.get("app_settings") is not None:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'app_settings'"
        ).fetchone()
        table_sql = row[0] if row is not None else ""
        if isinstance(table_sql, str) and not _app_settings_allows_current_keys(table_sql):
            logger.debug("Applying known SQLite schema migration: app_settings allowed keys")
            backup_table_name = _sqlite_backup_table_name("app_settings")
            connection.execute(f'DROP TABLE IF EXISTS "{backup_table_name}"')
            connection.execute(
                f'CREATE TABLE "{backup_table_name}" AS '
                'SELECT id, "key", value, created_at, updated_at FROM app_settings'
            )
            connection.execute("DROP TABLE app_settings")
            _create_table(connection, "app_settings")
            connection.execute(
                'INSERT INTO app_settings (id, "key", value, created_at, updated_at) '
                f'SELECT id, "key", value, created_at, updated_at FROM "{backup_table_name}"'
            )
            connection.execute(f'DROP TABLE "{backup_table_name}"')
            migrated = True

    site_columns = existing_columns.get("caddy_sites")
    added_placeholder_upstream = False
    if site_columns is not None and "upstream_url" not in site_columns:
        logger.warning(
            "Adding caddy_sites.upstream_url with placeholder default. "
            "Existing sites will be disabled until upstream_url is reviewed in the Sites UI."
        )
        connection.execute(
            "ALTER TABLE caddy_sites ADD COLUMN upstream_url TEXT NOT NULL DEFAULT 'http://placeholder.invalid'"
        )
        added_placeholder_upstream = True
        migrated = True
    if site_columns is not None and "upstream_url" in site_columns:
        migrated = _execute_sqlite_repair(
            connection,
            "UPDATE caddy_sites SET upstream_url = 'http://placeholder.invalid' WHERE upstream_url = ''",
            log_message="Repairing empty upstream_url values in caddy_sites",
        ) or migrated
    for column, definition in (
        ("caddy_directives", "TEXT"),
        ("enabled", "INTEGER NOT NULL DEFAULT 1"),
        ("maintenance_mode", "INTEGER NOT NULL DEFAULT 0"),
        ("site_name", "TEXT NOT NULL DEFAULT ''"),
    ):
        if site_columns is not None and column not in site_columns:
            logger.debug("Applying known SQLite schema migration: caddy_sites.%s", column)
            connection.execute(f"ALTER TABLE caddy_sites ADD COLUMN {column} {definition}")
            migrated = True
    if site_columns is not None:
        migrated = _execute_sqlite_repair(
            connection,
            "UPDATE caddy_sites "
            "SET site_name = trim(CASE WHEN instr(domain, ',') > 0 THEN substr(domain, 1, instr(domain, ',') - 1) ELSE domain END) "
            "WHERE site_name IS NULL OR site_name = ''",
            log_message="Repairing empty site_name values in caddy_sites",
        ) or migrated

    if added_placeholder_upstream:
        migrated = _execute_sqlite_repair(
            connection,
            "UPDATE caddy_sites SET enabled = 0 WHERE upstream_url = 'http://placeholder.invalid'",
            log_message="Disabling sites that require upstream_url review",
        ) or migrated

    if existing_columns.get("ssllabs_targets") is not None:
        migrated = _execute_sqlite_repair(
            connection,
            "UPDATE ssllabs_targets SET schedule_frequency = NULL "
            "WHERE schedule_frequency IS NOT NULL "
            f"AND schedule_frequency NOT IN ({_sql_string_list(SSLLABS_SCHEDULE_FREQUENCIES)})",
            log_message="Disabling unsupported SSL Labs schedule frequencies",
        ) or migrated

    user_columns = existing_columns.get("users")
    if user_columns is not None:
        for column, definition in (
            ("otp_secret", "TEXT"),
            ("otp_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("otp_recovery_codes", "TEXT"),
            ("otp_last_verified_counter", "INTEGER"),
            ("mail_pin_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in user_columns:
                logger.debug("Applying known SQLite schema migration: users.%s", column)
                connection.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
                migrated = True

    existing_installation_tables = (
        "app_settings",
        "caddyfile_snapshots",
        "caddy_config_versions",
        "caddy_sync_events",
        "caddy_sites",
        "ssllabs_targets",
        "ssllabs_scans",
        "ssllabs_rank_history",
    )
    existing_data_checks = [
        f"EXISTS (SELECT 1 FROM {table_name})"
        for table_name in existing_installation_tables
        if existing_columns.get(table_name) is not None
    ]
    if existing_columns.get("caddybuddy_state") is not None and existing_data_checks:
        # Existing installations that predate the onboarding wizard should be
        # marked as completed so they are not routed into the wizard on upgrade.
        now_iso = datetime.now(UTC).isoformat()
        state_json = json.dumps(
            {"status": "completed", "completed_at": now_iso},
            separators=(",", ":"),
        )
        cursor = connection.execute(
            "INSERT INTO caddybuddy_state (key, value, updated_at) "
            "SELECT 'caddy_onboarding_wizard', ?, ? "
            "WHERE NOT EXISTS "
            "  (SELECT 1 FROM caddybuddy_state WHERE key = 'caddy_onboarding_wizard') "
            f"AND ({' OR '.join(existing_data_checks)})",
            (state_json, now_iso),
        )
        if cursor.rowcount > 0:
            logger.info("Auto-completed onboarding wizard state for existing installation.")
            migrated = True

    return migrated


def _current_process_uid() -> int | str:
    """Return the current process uid when available."""
    get_uid = getattr(os, "getuid", None)
    if callable(get_uid):
        return get_uid()
    return "unknown"


def _ensure_sqlite_database_directory(database_path: Path) -> None:
    """Ensure the configured SQLite directory exists and the lock file can be created."""
    data_dir = database_path.parent
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        if not data_dir.is_dir():
            raise RuntimeError(
                f"Database directory does not exist and could not be created: {data_dir}"
            )
        lock_path = _sqlite_init_lock_path(database_path)
        with lock_path.open("a+b"):
            pass
    except OSError as exc:
        raise RuntimeError(
            f"SQLite database directory is not writable: {data_dir}. "
            f"Ensure permissions are correct (uid={_current_process_uid()})."
        ) from exc

    if database_path.exists():
        try:
            with database_path.open("a+b"):
                pass
        except OSError as exc:
            raise RuntimeError(
                f"SQLite database file is not writable: {database_path}"
            ) from exc


def _sqlite_init_lock_path(database_path: Path) -> Path:
    """Return the sidecar lock file used to serialize SQLite initialization."""
    return database_path.with_name(f".{database_path.name}.init.lock")


def _acquire_sqlite_init_lock(lock_file) -> None:
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)


def _release_sqlite_init_lock(lock_file) -> None:
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _raise_schema_error(kind: str, entries: list[str]) -> None:
    logger.error("Database schema missing %s: %s", kind, ", ".join(entries))
    raise RuntimeError(
        f"Existing database schema is missing {kind}: "
        f"{', '.join(entries)}. "
        "Startup will not apply unknown schema changes automatically. "
        "Reinitialize the database or add an explicit migration before starting the app."
    )


def _initialize_schema(connection: sqlite3.Connection, database_path: Path | None) -> None:
    """Create the schema on an empty database or validate and repair an existing one."""
    reference = _reference_schema()
    connection.execute("BEGIN IMMEDIATE")
    try:
        existing_tables = _read_table_names(connection)
        if not existing_tables:
            if database_path is not None:
                logger.info("Initializing new database: %s", database_path)
            else:
                logger.info("Initializing new in-memory database schema")
            for table_name in TABLE_DDL:
                _create_table(connection, table_name)
        else:
            _validate_existing_schema(connection, existing_tables, reference)
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def _validate_existing_schema(
    connection: sqlite3.Connection,
    existing_tables: set[str],
    reference: _ReferenceSchema,
) -> None:
    if _apply_known_table_migrations(connection, existing_tables):
        existing_tables = _read_table_names(connection)

    missing_tables = sorted(set(reference.columns).difference(existing_tables))
    if missing_tables:
        _raise_schema_error("tables", missing_tables)

    existing_columns = _read_table_columns(connection)
    if _apply_known_schema_migrations(connection, existing_columns):
        existing_columns = _read_table_columns(connection)

    missing_columns = [
        f"{table_name}.{column_name}"
        for table_name, expected in reference.columns.items()
        for column_name in sorted(expected.difference(existing_columns.get(table_name, set())))
    ]
    if missing_columns:
        _raise_schema_error("columns", missing_columns)

    existing_unique = _read_unique_constraints(connection)
    missing_unique = [
        f"{table_name}({', '.join(constraint)})"
        for table_name, expected in reference.unique_constraints.items()
        for constraint in sorted(expected.difference(existing_unique.get(table_name, set())))
    ]
    if missing_unique:
        _raise_schema_error("unique constraints", missing_unique)

    existing_indexes = _read_index_names(connection)
    missing_indexes = sorted(
        (table_name, index_name)
        for table_name, expected in reference.index_names.items()
        for index_name in expected.difference(existing_indexes.get(table_name, set()))
    )
    if missing_indexes:
        logger.warning(
            "Database schema missing indexes: %s — creating them now",
            ", ".join(f"{table}.{index}" for table, index in missing_indexes),
        )
        for _table_name, index_name in missing_indexes:
            connection.execute(reference.index_sql[index_name])
        logger.info("Successfully created %d missing index(es)", len(missing_indexes))


def _initialize_database(database_path: Path | None) -> None:
    factory = get_session_factory()
    connection = factory.open_connection()
    try:
        _initialize_schema(connection, database_path)
    finally:
        if database_path is not None:
            connection.close()


async def init_database() -> None:
    """Initialize schema with narrow SQLite repairs and otherwise refuse implicit upgrades.

    File-based SQLite databases use a Linux advisory file lock to serialize
    startup initialization across concurrent worker processes.
    """
    check_runtime()
    database_path = get_session_factory().database_path

    if database_path is None:
        await asyncio.to_thread(_initialize_database, None)
        return

    await asyncio.to_thread(_ensure_sqlite_database_directory, database_path)
    lock_path = _sqlite_init_lock_path(database_path)
    logger.debug("Acquiring SQLite init lock: %s", lock_path)
    with lock_path.open("a+b") as lock_file:
        await asyncio.to_thread(_acquire_sqlite_init_lock, lock_file)
        try:
            await asyncio.to_thread(_initialize_database, database_path)
        finally:
            await asyncio.to_thread(_release_sqlite_init_lock, lock_file)
            logger.debug("Released SQLite init lock: %s", lock_path)


async def dispose_database() -> None:
    """Close the shared in-memory connection and reset lazy session state."""
    global _session_factory
    with _lazy_init_lock:
        factory = _session_factory
        _session_factory = None
    if factory is not None:
        await asyncio.to_thread(factory.close)
