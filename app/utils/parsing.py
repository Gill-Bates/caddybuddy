#!/usr/bin/env python3
#
# app/utils/parsing.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

# Settings validate the bootstrap admin email with this pattern before the User entity sees it.
SIMPLE_EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
