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
