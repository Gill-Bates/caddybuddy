#!/usr/bin/env python3
#
# app/utils/version.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Application version for CaddyBuddy."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from gillbates_github_release_checker import project_version

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def get_version() -> str:
    """Return the version from pyproject.toml, else installed metadata, else 'dev'."""
    return project_version(_PROJECT_ROOT / "pyproject.toml", distribution="caddybuddy") or "dev"
