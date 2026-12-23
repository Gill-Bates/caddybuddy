#!/usr/bin/env python3
#
# app/config/logging.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Application logging binding over the shared ``gillbates-logging`` package.

The package owns the line format, the stdout/stderr split and the colour. This module adds the
URL secret redaction and the uvicorn logger wiring.
"""

from __future__ import annotations

import logging
import re

from gillbates_logging import LineLog

__all__ = ["LOG", "setup_logging"]

LOG = LineLog("caddybuddy")

_SENSITIVE_QUERY_PARAM_PATTERN = re.compile(
    r"((?:^|[?&;\s])(?:"
    r"token|access_token|refresh_token|id_token|"
    r"api[_-]?key|password|passwd|secret|client_secret|"
    r"(?:authorization[_-]?)?code|otp|passcode|"
    r"csrf(?:[_-]?token)?|code_verifier|"
    r"session|sessionid|sid|jwt"
    r")=)[^&;\s]*",
    re.IGNORECASE,
)
_QUIET_LOGGERS = ("multipart", "python_multipart")


def _redact_sensitive_query_params(value: str) -> str:
    return _SENSITIVE_QUERY_PARAM_PATTERN.sub(
        lambda match: f"{match.group(1)}***REDACTED***",
        value,
    )


class _RedactingFormatter(logging.Formatter):
    """Redact URL secrets in the finished line, so messages, access lines and tracebacks are covered."""

    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self._inner = inner

    def format(self, record: logging.LogRecord) -> str:
        return _redact_sensitive_query_params(self._inner.format(record))


def setup_logging(level_name: str) -> None:
    """Configure root logging and the uvicorn loggers (idempotent)."""
    LOG.setup(level_name)
    root = logging.getLogger()
    for handler in root.handlers:
        if handler.formatter is not None and not isinstance(handler.formatter, _RedactingFormatter):
            handler.setFormatter(_RedactingFormatter(handler.formatter))
    level = root.level
    # Uvicorn started without a log config adds no handlers, so these records reach the root handler.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).setLevel(level)
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(level, logging.WARNING))
