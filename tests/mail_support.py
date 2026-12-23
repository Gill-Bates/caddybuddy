#!/usr/bin/env python3
#
# tests/mail_support.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""A scripted stand-in for ``send_with_retry`` so no test talks to a mail server."""

from __future__ import annotations

import logging
import re
from email.message import EmailMessage
from typing import Self
from unittest.mock import patch

from gillbates_smtp_client import DeliveryReport, SendResult, UncertainSendError

SEND_TARGET = "app.services.mail_settings.send_with_retry"
OK = SendResult(
    ok=True, report=DeliveryReport(accepted_primary=("recipient@example.com",))
)
FAILED = SendResult(
    ok=False,
    error="SMTP/connection error (attempt 1/1): [Errno 111] Connection refused",
)
UNCERTAIN = SendResult(
    ok=False, error=UncertainSendError("connection lost during transfer")
)
_CODE_RE = re.compile(r"\b(\d{6})\b")


class FakeSmtp:
    """Records every built message and answers with the scripted results, repeating the last one."""

    def __init__(self, *results: SendResult) -> None:
        self._results = list(results) or [OK]
        self.messages: list[EmailMessage] = []
        self.configs: list[object] = []
        self.recipients: list[str] = []

    def __call__(
        self, config, build, from_addr, recipient, bcc=None, **kwargs
    ) -> SendResult:
        self.configs.append(config)
        self.recipients.append(recipient)
        self.messages.append(build([recipient]))
        return self._results.pop(0) if len(self._results) > 1 else self._results[0]

    def patch(self):
        return patch(SEND_TARGET, new=self)

    def codes(self) -> list[str]:
        found: list[str] = []
        for message in self.messages:
            body = message.get_body(preferencelist=("plain",))
            match = _CODE_RE.search(body.get_content() if body is not None else "")
            if match is not None:
                found.append(match.group(1))
        return found

    @property
    def last_code(self) -> str:
        return self.codes()[-1]


class LogCapture(logging.Handler):
    """Collects every log message of every logger while active, to prove secrets never reach a log line."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())

    def __enter__(self) -> Self:
        root = logging.getLogger()
        self._previous_level = root.level
        root.addHandler(self)
        root.setLevel(logging.DEBUG)
        return self

    def __exit__(self, *exc_info: object) -> None:
        root = logging.getLogger()
        root.removeHandler(self)
        root.setLevel(self._previous_level)
