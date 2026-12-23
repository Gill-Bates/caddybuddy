#!/usr/bin/env python3
#
# tests/test_otp.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import hashlib
import hmac
import json
import unittest

from app.utils.otp import (
    RecoveryMatch,
    build_provisioning_uri,
    consume_recovery_code,
    generate_recovery_codes,
    generate_totp_secret,
    provisioning_qr_data_url,
    serialize_recovery_codes,
    verify_totp,
)
from tests.totp_oracle import totp_code

_KEY = b"unit-test-recovery-key-32-bytes!"


def _legacy_digest(code: str, key: bytes = _KEY) -> str:
    """Plain HMAC-SHA256 digest as stored before the move to the toolkit."""
    return hmac.digest(key, code.encode("ascii"), hashlib.sha256).hex()


def _legacy_stored(codes: list[str], key: bytes = _KEY) -> str:
    return json.dumps([_legacy_digest(code, key) for code in codes], separators=(",", ":"))


class OtpUtilityTests(unittest.TestCase):
    def test_generated_totp_secret_verifies_a_current_code(self) -> None:
        secret = generate_totp_secret()
        counter = 1_234_567
        self.assertEqual(verify_totp(secret, totp_code(secret, counter), now=counter * 30), counter)

    def test_totp_rejects_adjacent_time_step(self) -> None:
        secret = generate_totp_secret()
        counter = 1_234_567
        self.assertIsNone(verify_totp(secret, totp_code(secret, counter - 1), now=counter * 30))

    def test_totp_rejects_a_step_that_was_already_used(self) -> None:
        secret = generate_totp_secret()
        counter = 1_234_567
        code = totp_code(secret, counter)
        self.assertIsNone(verify_totp(secret, code, now=counter * 30, last_step=counter))
        self.assertEqual(verify_totp(secret, code, now=counter * 30, last_step=counter - 1), counter)

    def test_totp_rejects_malformed_codes_and_unusable_secrets(self) -> None:
        secret = generate_totp_secret()
        self.assertIsNone(verify_totp(secret, "12345", now=0))
        self.assertIsNone(verify_totp(secret, "abcdef", now=0))
        self.assertIsNone(verify_totp("", "123456", now=0))

    def test_provisioning_uri_carries_secret_and_issuer(self) -> None:
        uri = build_provisioning_uri("JBSWY3DPEHPK3PXP", "admin", issuer="CaddyBuddy")
        self.assertEqual(
            uri,
            "otpauth://totp/CaddyBuddy%3Aadmin?secret=JBSWY3DPEHPK3PXP&issuer=CaddyBuddy&algorithm=SHA1&digits=6&period=30",
        )

    def test_provisioning_qr_is_a_png_data_url(self) -> None:
        qr_data_url = provisioning_qr_data_url("otpauth://totp/CaddyBuddy:admin?secret=ABC&issuer=CaddyBuddy")
        self.assertTrue(qr_data_url.startswith("data:image/png;base64,"))


class RecoveryCodeTests(unittest.TestCase):
    def test_recovery_code_is_hashed_and_consumed_once(self) -> None:
        codes = generate_recovery_codes()
        stored = serialize_recovery_codes(codes, key=_KEY)
        self.assertNotIn(codes[0], stored)
        match, remaining = consume_recovery_code(codes[0], stored, key=_KEY)
        again, _unchanged = consume_recovery_code(codes[0], remaining, key=_KEY)
        self.assertIs(match, RecoveryMatch.CURRENT)
        self.assertIs(again, RecoveryMatch.NONE)
        self.assertEqual(len(json.loads(remaining)), len(codes) - 1)

    def test_new_digests_differ_from_the_legacy_digests_of_the_same_codes(self) -> None:
        codes = generate_recovery_codes(count=3)
        self.assertEqual(
            set(json.loads(serialize_recovery_codes(codes, key=_KEY))) & set(json.loads(_legacy_stored(codes))),
            set(),
        )

    def test_wrong_and_malformed_codes_are_rejected_without_changing_the_list(self) -> None:
        codes = generate_recovery_codes(count=2)
        for stored in (serialize_recovery_codes(codes, key=_KEY), _legacy_stored(codes)):
            for candidate in ("0123456789abcdef", "", "short", "x" * 16, json.loads(stored)[0]):
                with self.subTest(candidate=candidate):
                    match, remaining = consume_recovery_code(candidate, stored, key=_KEY)
                    self.assertIs(match, RecoveryMatch.NONE)
                    self.assertEqual(remaining, stored)

    def test_recovery_code_tolerates_stored_json_that_is_not_a_list(self) -> None:
        for stored in (None, "", "null", "123", '"abc"', "not json"):
            with self.subTest(stored=stored):
                self.assertEqual(
                    consume_recovery_code("0123456789abcdef", stored, key=_KEY),
                    (RecoveryMatch.NONE, "[]"),
                )

    def test_malformed_input_cannot_consume_the_legacy_dummy_code(self) -> None:
        stored = _legacy_stored(["0" * 16])
        for candidate in ("", "0" * 17):
            with self.subTest(candidate=candidate):
                self.assertEqual(
                    consume_recovery_code(candidate, stored, key=_KEY),
                    (RecoveryMatch.NONE, stored),
                )

    def test_legacy_recovery_code_is_accepted_exactly_once(self) -> None:
        codes = generate_recovery_codes(count=3)
        stored = _legacy_stored(codes)
        match, remaining = consume_recovery_code(codes[1].upper(), stored, key=_KEY)
        self.assertIs(match, RecoveryMatch.LEGACY)
        self.assertEqual(json.loads(remaining), [_legacy_digest(codes[0]), _legacy_digest(codes[2])])
        again, unchanged = consume_recovery_code(codes[1], remaining, key=_KEY)
        self.assertIs(again, RecoveryMatch.NONE)
        self.assertEqual(unchanged, remaining)

    def test_legacy_and_current_digests_in_one_list_each_match_once(self) -> None:
        legacy_code, current_code = generate_recovery_codes(count=2)
        stored = json.dumps(
            [_legacy_digest(legacy_code), *json.loads(serialize_recovery_codes([current_code], key=_KEY))],
            separators=(",", ":"),
        )
        match, remaining = consume_recovery_code(current_code, stored, key=_KEY)
        self.assertIs(match, RecoveryMatch.CURRENT)
        self.assertEqual(json.loads(remaining), [_legacy_digest(legacy_code)])
        match, remaining = consume_recovery_code(legacy_code, stored, key=_KEY)
        self.assertIs(match, RecoveryMatch.LEGACY)
        self.assertEqual(json.loads(remaining), json.loads(stored)[1:])

    def test_legacy_digest_with_a_different_key_does_not_match(self) -> None:
        code = generate_recovery_codes(count=1)[0]
        match, _remaining = consume_recovery_code(code, _legacy_stored([code], b"another-key-of-32-bytes-length!!"), key=_KEY)
        self.assertIs(match, RecoveryMatch.NONE)


if __name__ == "__main__":
    unittest.main()
