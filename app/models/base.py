#!/usr/bin/env python3
#
# app/models/base.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from typing import Any, ClassVar, Self


def utc_now() -> datetime:
    return datetime.now(UTC)


def encode_datetime(value: datetime | None) -> str | None:
    """Return the ISO 8601 UTC text stored in the database."""
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def decode_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("database datetime must include timezone information")
    return parsed.astimezone(UTC)


DATETIME = {"kind": "datetime"}
BOOL = {"kind": "bool"}
JSON = {"kind": "json"}
Validators = dict[str, Callable[[Any], Any]]


@dataclass(eq=False, kw_only=True)
class Model:
    """Plain row object whose validated fields are normalized on every assignment.

    Rows read from the database bypass validation, so legacy values load unchanged.
    """

    __table__: ClassVar[str]
    __validators__: ClassVar[Validators] = {}

    def __setattr__(self, name: str, value: Any) -> None:
        validator = self.__validators__.get(name)
        object.__setattr__(self, name, validator(value) if validator is not None else value)

    @classmethod
    def column_names(cls) -> tuple[str, ...]:
        return tuple(item.name for item in fields(cls))

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        instance = cls.__new__(cls)
        for item in fields(cls):
            value = row[item.name]
            kind = item.metadata.get("kind")
            if value is not None:
                if kind == "datetime":
                    value = decode_datetime(value)
                elif kind == "bool":
                    value = bool(value)
                elif kind == "json":
                    value = json.loads(value)
            object.__setattr__(instance, item.name, value)
        return instance

    def to_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            kind = item.metadata.get("kind")
            if value is not None:
                if kind == "datetime":
                    value = encode_datetime(value)
                elif kind == "bool":
                    value = int(value)
                elif kind == "json":
                    value = json.dumps(value)
            params[item.name] = value
        return params


@dataclass(eq=False, kw_only=True)
class TimestampMixin:
    created_at: datetime = field(default_factory=utc_now, metadata=DATETIME)
    updated_at: datetime = field(default_factory=utc_now, metadata=DATETIME)
