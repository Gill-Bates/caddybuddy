#!/usr/bin/env python3
#
# tests/test_mail_templates.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import re
import unittest
from email import message_from_bytes, policy
from pathlib import Path
from typing import Any

from app.utils.mail_templates import (
    RenderedMail,
    build_mail_message,
    render_mail_pin,
    render_smtp_test,
)

_CSS = Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "app.css"
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
# Opaque mail-safe equivalents of translucent app tokens; mail clients do not reliably render rgba().
_MAIL_ONLY_COLOURS = {"#ffffff", "#d6d0c2", "#ecf4f3", "#c3dddb"}


def _pin(
    *,
    purpose: Any = "login",
    username: str = "alice",
    code: str = "123456",
    expires_minutes: int = 10,
) -> RenderedMail:
    return render_mail_pin(
        purpose=purpose, username=username, code=code, expires_minutes=expires_minutes
    )


class MailPinRenderTests(unittest.TestCase):
    def test_both_parts_carry_the_same_code_and_minutes(self) -> None:
        for purpose in ("login", "enroll"):
            with self.subTest(purpose=purpose):
                mail = _pin(purpose=purpose, code="048152", expires_minutes=7)
                for body in (mail.html, mail.text):
                    self.assertIn("048152", body)
                    self.assertIn("7 minutes", body)
                self.assertIn("048152", mail.subject)
                self.assertNotIn("\n", mail.subject)
                self.assertFalse(mail.subject.startswith("Subject:"))

    def test_html_has_no_link_image_script_style_or_password(self) -> None:
        for mail in (_pin(), _pin(purpose="enroll"), render_smtp_test()):
            lowered = mail.html.lower()
            for forbidden in (
                "href",
                "http://",
                "https://",
                "<img",
                "<script",
                "<style",
                "password",
            ):
                self.assertNotIn(forbidden, lowered)
            self.assertNotIn("http", mail.text.lower())

    def test_purposes_differ_in_wording_only(self) -> None:
        login, enroll = _pin(purpose="login"), _pin(purpose="enroll")
        self.assertNotEqual(login.html, enroll.html)
        self.assertNotEqual(login.text, enroll.text)
        self.assertIn("sign in", login.text)
        self.assertIn("confirm", enroll.text)

    def test_username_is_escaped_in_html_and_verbatim_in_text(self) -> None:
        mail = _pin(username="<script>alert(1)</script> & co")
        self.assertNotIn("<script>", mail.html)
        self.assertIn("&lt;script&gt;", mail.html)
        self.assertIn("<script>alert(1)</script> & co", mail.text)

    def test_malformed_input_is_rejected(self) -> None:
        for code in ("12345", "1234567", "12345a", "١٢٣٤٥٦", "123 56", ""):
            with self.subTest(code=code), self.assertRaises(ValueError):
                _pin(code=code)
        with self.assertRaises(ValueError):
            _pin(purpose="reset")
        with self.assertRaises(ValueError):
            _pin(expires_minutes=0)

    def test_repr_does_not_leak_the_code(self) -> None:
        self.assertNotIn("123456", repr(_pin()))

    def test_html_colours_come_from_the_app_palette(self) -> None:
        css_colours = {
            value.lower() for value in _HEX.findall(_CSS.read_text(encoding="utf-8"))
        }
        for mail in (_pin(), _pin(purpose="enroll"), render_smtp_test()):
            used = {value.lower() for value in _HEX.findall(mail.html)}
            self.assertTrue(used)
            self.assertLessEqual(used, css_colours | _MAIL_ONLY_COLOURS)


class SmtpTestRenderTests(unittest.TestCase):
    def test_smtp_test_mail_has_no_code_and_a_subject(self) -> None:
        mail = render_smtp_test()
        self.assertIn("SMTP settings work", mail.html)
        self.assertEqual(mail.subject, "CaddyBuddy SMTP test")
        self.assertIsNone(re.search(r"\d{6}", mail.html + mail.text))


class BuildMailMessageTests(unittest.TestCase):
    def _build(self, **overrides: str) -> bytes:
        arguments = {
            "sender_name": "CaddyBuddy",
            "sender_address": "noreply@example.org",
            "recipient": "a@example.org",
        }
        arguments.update(overrides)
        return build_mail_message(_pin(), **arguments).as_bytes()

    def test_message_is_text_first_multipart_alternative(self) -> None:
        parsed = message_from_bytes(self._build(), policy=policy.default)
        self.assertEqual(parsed.get_content_type(), "multipart/alternative")
        self.assertEqual(
            [part.get_content_type() for part in parsed.iter_parts()],
            ["text/plain", "text/html"],
        )
        self.assertEqual(parsed["Auto-Submitted"], "auto-generated")
        self.assertEqual(parsed["To"], "a@example.org")
        self.assertIn("123456", parsed["Subject"])
        self.assertIn("123456", parsed.get_body(("plain",)).get_content())
        self.assertIn("123456", parsed.get_body(("html",)).get_content())

    def test_line_breaks_in_names_cannot_add_headers(self) -> None:
        injected = "Evil\r\nBcc: victim@example.org"
        raw = build_mail_message(
            _pin(username=injected),
            sender_name=injected,
            sender_address="noreply@example.org",
            recipient="a@example.org\r\nBcc: victim@example.org",
        ).as_bytes()
        header_block = raw.split(b"\n\n", 1)[0]
        parsed = message_from_bytes(raw, policy=policy.default)
        self.assertIsNone(parsed["Bcc"])
        self.assertNotIn(b"\nBcc:", header_block)
        self.assertNotIn(b"\r\nBcc:", header_block)
        self.assertNotIn(
            "\n", _pin(username=injected).text.split("Hello", 1)[1].split(",", 1)[0]
        )


if __name__ == "__main__":
    unittest.main()
