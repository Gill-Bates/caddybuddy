#!/usr/bin/env python3
#
# tests/test_admin_targets.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import unittest

from app.utils.admin_targets import ALLOWED_ADMIN_HOSTS, validate_admin_host


class ValidateAdminHostTests(unittest.TestCase):
    def test_allows_the_configured_hosts_and_private_addresses(self) -> None:
        for host in (*ALLOWED_ADMIN_HOSTS, "127.0.0.1", "10.0.0.1"):
            with self.subTest(host=host):
                validate_admin_host(host)

    def test_rejects_public_hosts_and_metadata_targets(self) -> None:
        for host, pattern in (
            ("example.com", "not allowed"),
            ("8.8.8.8", "not allowed"),
            ("metadata.google.internal", "Blocked Caddy admin target"),
            ("   ", "must not be empty"),
        ):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, pattern):
                validate_admin_host(host)
