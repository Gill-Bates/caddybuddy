#!/usr/bin/env python3
#
# tests/test_rate_limit.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.config.limiter import (
    RateLimitExceededError,
    SlidingWindow,
    limiter,
    rate_limit,
    rate_limit_key,
)


@pytest.fixture(autouse=True)
def restore_limiter():
    original = limiter.enabled
    limiter.enabled = True
    yield
    limiter.enabled = original


def test_sliding_window_keeps_active_clients_and_expires_old_hits():
    now = [0.0]
    counter = SlidingWindow(2, 60, lambda: now[0])
    assert counter.hit("client") is None
    assert counter.hit("client") is None
    assert counter.hit("client") == 60
    assert counter.hit("other") is None
    now[0] = 60
    assert counter.hit("client") is None


def test_ipv6_addresses_share_a_64_bit_prefix():
    def request(host):
        return Request({"type": "http", "client": (host, 1234)})

    assert rate_limit_key(request("2001:db8:1:2::1")) == rate_limit_key(request("2001:db8:1:2::2"))
    assert rate_limit_key(request("2001:db8:1:2::1")) != rate_limit_key(request("2001:db8:1:3::1"))


def test_capacity_shares_overflow_without_resetting_active_limits(monkeypatch):
    monkeypatch.setattr("app.config.limiter.MAX_KEYS", 1)
    now = [0.0]
    counter = SlidingWindow(2, 60, lambda: now[0])
    assert counter.hit("known") is None
    assert counter.hit("known") is None
    assert counter.hit("new-one") is None
    assert counter.hit("new-two") is None
    assert counter.hit("new-three") == 60
    assert counter.hit("known") == 60
    now[0] = 60
    assert counter.hit("new-three") is None
    assert counter.hit("new-three") is None
    assert counter.hit("new-three") == 60


def test_capacity_cleanup_keeps_a_refreshed_client(monkeypatch):
    monkeypatch.setattr("app.config.limiter.MAX_KEYS", 1)
    now = [0.0]
    counter = SlidingWindow(2, 60, lambda: now[0])
    assert counter.hit("known") is None
    assert counter.hit("overflow") is None
    now[0] = 30
    assert counter.hit("known") is None
    now[0] = 60
    assert counter.hit("another") is None
    assert counter.hit("known") is None
    assert counter.hit("known") == 30


def test_overflow_limit_survives_a_slot_becoming_available(monkeypatch):
    monkeypatch.setattr("app.config.limiter.MAX_KEYS", 1)
    now = [0.0]
    counter = SlidingWindow(1, 60, lambda: now[0])
    assert counter.hit("known") is None
    now[0] = 30
    assert counter.hit("overflow") is None
    now[0] = 60
    assert counter.hit("overflow") == 30
    now[0] = 90
    assert counter.hit("overflow") is None


def test_ipv4_mapped_addresses_keep_separate_buckets():
    def request(host):
        return Request({"type": "http", "client": (host, 1234)})

    assert rate_limit_key(request("::ffff:192.0.2.1")) == "192.0.2.1"
    assert rate_limit_key(request("::ffff:192.0.2.1")) != rate_limit_key(request("::ffff:192.0.2.2"))


def test_limits_count_rejected_authentication_and_can_be_disabled():
    app = FastAPI()

    @app.exception_handler(RateLimitExceededError)
    async def limited(_request, exc):
        return JSONResponse({"error": "limited"}, status_code=429, headers={"Retry-After": str(exc.retry_after)})

    def reject_auth():
        raise HTTPException(status_code=401)

    @app.get("/protected", dependencies=[Depends(rate_limit("2/minute")), Depends(reject_auth)])
    def protected():
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/protected").status_code == 401
        assert client.get("/protected").status_code == 401
        response = client.get("/protected")
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0
        limiter.enabled = False
        assert client.get("/protected").status_code == 401


def test_overflow_traffic_does_not_lock_out_new_clients_after_slots_expire(monkeypatch):
    monkeypatch.setattr("app.config.limiter.MAX_KEYS", 2)
    now = [0.0]
    counter = SlidingWindow(1, 60, lambda: now[0])
    for key in ("first", "second", "untracked"):
        assert counter.hit(key) is None
    for step in range(1, 5):
        now[0] = step * 60
        counter.hit("untracked")
    now[0] = 360
    assert counter.hit("fresh") is None
