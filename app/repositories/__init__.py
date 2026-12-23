#!/usr/bin/env python3
#
# app/repositories/__init__.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Repository package."""

from app.repositories.app_settings import app_settings_repository
from app.repositories.mail_pin import mail_pin_repository
from app.repositories.passkeys import DuplicatePasskeyError, passkey_repository
from app.repositories.sites import DuplicateSiteError, site_repository
from app.repositories.ssllabs import ssllabs_repository
from app.repositories.users import DuplicateUserError, user_repository

__all__ = [
    "DuplicatePasskeyError",
    "DuplicateSiteError",
    "DuplicateUserError",
    "app_settings_repository",
    "mail_pin_repository",
    "passkey_repository",
    "site_repository",
    "ssllabs_repository",
    "user_repository",
]
