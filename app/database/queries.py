#!/usr/bin/env python3
#
# app/database/queries.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Row helpers shared by the repositories and transaction-bound services.

Every function takes the sqlite3 connection of a ``DbSession`` and is meant to be
passed to ``DbSession.read`` or ``DbSession.write``. Identifiers come from the
model classes only; values are always bound parameters.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from app.models.base import Model, utc_now


def fetch_one[M: Model](connection: sqlite3.Connection, model: type[M], sql: str, params: Sequence[Any] = ()) -> M | None:
    row = connection.execute(sql, params).fetchone()
    return None if row is None else model.from_row(row)


def fetch_all[M: Model](connection: sqlite3.Connection, model: type[M], sql: str, params: Sequence[Any] = ()) -> list[M]:
    return [model.from_row(row) for row in connection.execute(sql, params)]


def fetch_value(connection: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> Any:
    row = connection.execute(sql, params).fetchone()
    return None if row is None else row[0]


def select_columns(model: type[Model]) -> str:
    """Return the quoted column list of a model for SELECT statements."""
    return ", ".join(f'"{name}"' for name in model.column_names())


def insert_row[M: Model](connection: sqlite3.Connection, instance: M) -> M:
    """Insert a model and store the generated primary key on it."""
    params = instance.to_params()
    generate_id = "id" in params and params["id"] is None
    if generate_id:
        del params["id"]
    columns = ", ".join(f'"{name}"' for name in params)
    placeholders = ", ".join(f":{name}" for name in params)
    cursor = connection.execute(
        f'INSERT INTO "{instance.__table__}" ({columns}) VALUES ({placeholders})',
        params,
    )
    if generate_id:
        object.__setattr__(instance, "id", cursor.lastrowid)
    return instance


def update_row(connection: sqlite3.Connection, instance: Model, *, key: str = "id") -> None:
    """Write every column of a model back to its row, refreshing ``updated_at`` when present."""
    if "updated_at" in instance.column_names() and "created_at" in instance.column_names():
        object.__setattr__(instance, "updated_at", utc_now())
    params = instance.to_params()
    assignments = ", ".join(f'"{name}" = :{name}' for name in params if name != key)
    connection.execute(f'UPDATE "{instance.__table__}" SET {assignments} WHERE "{key}" = :{key}', params)


def delete_row(connection: sqlite3.Connection, instance: Model, *, key: str = "id") -> None:
    connection.execute(f'DELETE FROM "{instance.__table__}" WHERE "{key}" = ?', (getattr(instance, key),))
