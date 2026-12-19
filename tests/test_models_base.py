#!/usr/bin/env python3
#
# tests/test_models_base.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import sqlite3
import unittest
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone

from app.database.queries import fetch_one, insert_row
from app.models.base import DATETIME, Model, decode_datetime, encode_datetime


@dataclass(eq=False, kw_only=True)
class _TimestampRecord(Model):
    __table__ = "test_timestamp_records"

    id: int | None = None
    happened_at: datetime = field(metadata=DATETIME)


class UTCDateTimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            "CREATE TABLE test_timestamp_records (id INTEGER NOT NULL PRIMARY KEY, happened_at VARCHAR(32) NOT NULL)"
        )

    def tearDown(self) -> None:
        self.connection.close()

    def test_sqlite_roundtrip_returns_utc_aware_datetime(self) -> None:
        source = datetime(2026, 5, 27, 14, 34, 56, tzinfo=timezone(timedelta(hours=2)))
        insert_row(self.connection, _TimestampRecord(happened_at=source))
        loaded = fetch_one(self.connection, _TimestampRecord, "SELECT id, happened_at FROM test_timestamp_records")
        assert loaded is not None
        self.assertEqual(loaded.happened_at.tzinfo, UTC)
        self.assertEqual(loaded.happened_at, source.astimezone(UTC))

    def test_encoding_rejects_naive_datetime(self) -> None:
        # The naive value is the whole point of this test, so build it explicitly.
        naive = datetime(2026, 5, 27, 12, 34, 56, tzinfo=UTC).replace(tzinfo=None)
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            insert_row(self.connection, _TimestampRecord(happened_at=naive))
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            encode_datetime(naive)

    def test_decoding_rejects_text_without_timezone(self) -> None:
        with self.assertRaisesRegex(ValueError, "timezone"):
            decode_datetime("2026-05-27T12:34:56")
        self.assertIsNone(decode_datetime(None))


if __name__ == "__main__":
    unittest.main()
