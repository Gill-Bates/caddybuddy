#!/usr/bin/env python3
#
# tests/db_support.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Real SQLite databases for tests that exercise repositories and services."""

from __future__ import annotations

from pathlib import Path

from app.database.queries import insert_row
from app.database.session import DbSession, SessionFactory, _initialize_schema
from app.models.base import Model


def create_test_session_factory(database_path: Path) -> SessionFactory:
    """Create the application schema in a new file and return a factory for it."""
    factory = SessionFactory(database_path)
    connection = factory.open_connection()
    try:
        _initialize_schema(connection, database_path)
    finally:
        connection.close()
    return factory


async def add_rows(session: DbSession, *items: Model) -> None:
    """Insert model instances in the session's current transaction."""
    for item in items:
        await session.write(insert_row, item)
