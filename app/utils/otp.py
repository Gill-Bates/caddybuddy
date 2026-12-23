#!/usr/bin/env python3
#
# app/utils/otp.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""TOTP, provisioning QR-code, and recovery-code helpers on top of ``gillbates-auth-toolkit``."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from enum import StrEnum

import gillbates_auth_toolkit as auth_toolkit

_LEGACY_CODE_RE = re.compile(r"^[a-f0-9]{16}$", re.ASCII)
_LEGACY_DUMMY_CODE = "0" * 16


class RecoveryMatch(StrEnum):
    """Which stored digest format a recovery code matched."""

    NONE = "none"
    CURRENT = "current"
    LEGACY = "legacy"


def generate_totp_secret() -> str:
    """Return a 160-bit Base32 secret suitable for RFC 6238 TOTP."""
    return auth_toolkit.generate_secret()


def build_provisioning_uri(secret: str, username: str, *, issuer: str) -> str:
    """Build an ``otpauth://`` URI for an authenticator application."""
    return auth_toolkit.provisioning_uri(secret, username, issuer=issuer)


def provisioning_qr_data_url(provisioning_uri: str) -> str:
    """Encode a provisioning URI as an in-memory PNG data URL."""
    return auth_toolkit.qr_data_url(provisioning_uri)


def verify_totp(
    secret: str,
    code: str,
    *,
    now: float | None = None,
    last_step: int | None = None,
) -> int | None:
    """Return the accepted time-step counter for a current six-digit TOTP code.

    Steps up to and including ``last_step`` never match. The caller still stores the new
    counter with a conditional update, which closes the race between two requests.
    """
    return auth_toolkit.verify(secret, code, now=time.time() if now is None else now, last_step=last_step)


def generate_recovery_codes(*, count: int = 8) -> list[str]:
    """Generate high-entropy, single-use recovery codes."""
    return auth_toolkit.generate_recovery_codes(count=count)


def serialize_recovery_codes(codes: list[str], *, key: bytes) -> str:
    """Return a JSON list of keyed recovery-code digests for storage."""
    return auth_toolkit.hash_recovery_codes(codes, key=key)


def consume_recovery_code(candidate: str, stored_json: str | None, *, key: bytes) -> tuple[RecoveryMatch, str]:
    """Verify a recovery code and return the match kind and the replacement digest list.

    Codes issued before the move to ``gillbates-auth-toolkit`` are stored as plain
    HMAC-SHA256 digests, which the toolkit cannot match. They stay accepted, each once,
    until the legacy path is removed. Removal criterion: ``_consume_legacy`` and the
    ``LEGACY`` match are dropped in 1.7.0, as announced in ``CHANGELOG.md``. The toolkit
    keeps legacy digests in the list because they are well-formed 64-character hex digests.

    Both formats are always computed and compared against every stored entry, so the
    work does not depend on which format the code uses.
    """
    current, remaining = auth_toolkit.consume_recovery_code(candidate, stored_json, key=key)
    legacy, legacy_remaining = _consume_legacy(candidate, remaining, key=key)
    if current:
        return RecoveryMatch.CURRENT, remaining
    if legacy:
        return RecoveryMatch.LEGACY, legacy_remaining
    return RecoveryMatch.NONE, remaining


def _consume_legacy(candidate: str, stored_json: str, *, key: bytes) -> tuple[bool, str]:
    """Match a candidate against plain HMAC-SHA256 digests and drop the first match."""
    normalized = candidate.strip().lower() if isinstance(candidate, str) else ""
    well_formed = _LEGACY_CODE_RE.fullmatch(normalized) is not None
    probe = hmac.digest(key, (normalized if well_formed else _LEGACY_DUMMY_CODE).encode("ascii"), hashlib.sha256).hex()
    digests: list[str] = json.loads(stored_json)
    remaining: list[str] = []
    found = False
    for digest in digests:
        equal = hmac.compare_digest(probe, digest)
        if equal and well_formed and not found:
            found = True
            continue
        remaining.append(digest)
    return found, json.dumps(remaining, separators=(",", ":"))
