#!/usr/bin/env python3
#
# app/utils/admin_targets.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Host names CaddyBuddy accepts as Caddy Admin API targets.

The settings validator and the admin client must agree on this set, so both read it here.
The address rules themselves live in `gillbates_caddy2_client`.
"""

from __future__ import annotations

from gillbates_caddy2_client import validate_admin_host as _validate_admin_host

ALLOWED_ADMIN_HOSTS = frozenset({"localhost", "host.docker.internal", "caddy"})


def validate_admin_host(host: str) -> None:
    """Raise ValueError when `host` is not an acceptable Caddy admin target."""
    _validate_admin_host(host, ALLOWED_ADMIN_HOSTS)
