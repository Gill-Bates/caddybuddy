#!/usr/bin/env python3
#
# tests/test_logging_config.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import logging
import sys
import unittest
from unittest.mock import patch

from app.config.logging import (
    LOG,
    _redact_sensitive_query_params,
    _RedactingFormatter,
    setup_logging,
)


class LoggingConfigTests(unittest.TestCase):
    def test_redact_sensitive_query_params_handles_delimiters_and_common_secret_names(self) -> None:
        value = (
            "GET /callback?foo=bar&token=abc&client_secret=def;refresh_token=ghi "
            "jwt=jkl api-key=mno authorization_code=oauth otp=123456 nested_token=keep"
        )

        redacted = _redact_sensitive_query_params(value)

        self.assertIn("token=***REDACTED***", redacted)
        self.assertIn("client_secret=***REDACTED***", redacted)
        self.assertIn("refresh_token=***REDACTED***", redacted)
        self.assertIn("jwt=***REDACTED***", redacted)
        self.assertIn("api-key=***REDACTED***", redacted)
        self.assertIn("authorization_code=***REDACTED***", redacted)
        self.assertIn("otp=***REDACTED***", redacted)
        self.assertIn("nested_token=keep", redacted)

    def test_formatter_redacts_message_and_uses_line_format(self) -> None:
        formatter = _RedactingFormatter(LOG.formatter())
        record = logging.LogRecord(
            "app.test", logging.INFO, __file__, 1, "Request /login?password=hunter2&sid=abc123", (), None
        )
        output = formatter.format(record)
        self.assertIn("password=***REDACTED***", output)
        self.assertIn("sid=***REDACTED***", output)
        self.assertNotIn("hunter2", output)
        self.assertRegex(output, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC \| INFO +\| caddybuddy \| ")

    def test_formatter_redacts_secrets_in_tracebacks(self) -> None:
        formatter = _RedactingFormatter(LOG.formatter())
        try:
            raise RuntimeError("GET /cb?access_token=secret-value failed")
        except RuntimeError:
            exc_info = sys.exc_info()
        record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, "failed", (), exc_info)
        output = formatter.format(record)
        self.assertIn("access_token=***REDACTED***", output)
        self.assertNotIn("secret-value", output)

    def test_formatter_redacts_uvicorn_access_request_line(self) -> None:
        formatter = _RedactingFormatter(LOG.formatter())
        record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %s',
            ("127.0.0.1:1234", "GET", "/login?api_key=secret", "1.1", 200),
            None,
        )
        output = formatter.format(record)
        self.assertIn("api_key=***REDACTED***", output)
        self.assertNotIn("api_key=secret", output)

    def test_setup_logging_wraps_root_handler_and_quiets_multipart(self) -> None:
        root = logging.getLogger()
        saved_handlers, saved_level = root.handlers[:], root.level
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(LOG.formatter())

        def fake_setup(level_name: str) -> None:
            root.handlers[:] = [stream_handler]
            root.setLevel(level_name)

        try:
            with patch.object(LOG, "setup", side_effect=fake_setup):
                setup_logging("DEBUG")
                setup_logging("DEBUG")
            self.assertIsInstance(stream_handler.formatter, _RedactingFormatter)
            self.assertNotIsInstance(stream_handler.formatter._inner, _RedactingFormatter)
            self.assertEqual(logging.getLogger("uvicorn.access").level, logging.DEBUG)
            self.assertEqual(logging.getLogger("python_multipart").level, logging.WARNING)
        finally:
            root.handlers[:] = saved_handlers
            root.setLevel(saved_level)
            for name in ("multipart", "python_multipart", "uvicorn", "uvicorn.error", "uvicorn.access"):
                logging.getLogger(name).setLevel(logging.NOTSET)


if __name__ == "__main__":
    unittest.main()