#!/usr/bin/env python3
#
# tests/test_smoke_image.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Expectations of tools/smoke_image.py."""

import pytest
import smoke_image as si


def test_health_probe_returns_the_second_it_passed():
    answers = iter([False, False, True])
    assert (
        si.wait_healthy(lambda: next(answers), lambda: True, sleep=lambda _: None) == 3
    )


def test_a_stopped_container_fails_immediately():
    with pytest.raises(si.SmokeError, match="exited"):
        si.wait_healthy(lambda: False, lambda: False, sleep=lambda _: None)


def test_health_timeout_fails():
    with pytest.raises(si.SmokeError, match="timeout"):
        si.wait_healthy(lambda: False, lambda: True, attempts=3, sleep=lambda _: None)


def test_version_must_match_exactly():
    si.check_version("1.2.3", "1.2.3")
    with pytest.raises(si.SmokeError):
        si.check_version("1.2.3-rc.1", "1.2.3")


def test_a_shipped_caddy_binary_fails():
    si.check_no_caddy(False)
    with pytest.raises(si.SmokeError):
        si.check_no_caddy(True)


def test_architecture_name_is_validated_before_anything_runs():
    with pytest.raises(si.SmokeError, match="architecture"):
        si.smoke("id", "../x", "linux/amd64", "1.0.0")
