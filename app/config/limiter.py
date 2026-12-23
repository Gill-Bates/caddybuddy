#!/usr/bin/env python3
#
# app/config/limiter.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Per-route sliding-window limits, keyed by the Uvicorn-resolved client address."""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from ipaddress import IPv6Network, ip_address

from fastapi import Request

logger = logging.getLogger(__name__)
MAX_KEYS = 10_000
_UNITS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}
_LIMIT = re.compile(r"^\s*(\d+)\s*/\s*(second|minute|hour|day)s?\s*$")


class RateLimitExceededError(Exception):
    def __init__(self, retry_after: int, limit: str) -> None:
        super().__init__(f"Rate limit exceeded ({limit})")
        self.retry_after = retry_after
        self.limit = limit


class SlidingWindow:
    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._overflow: deque[float] = deque()
        self._next_cleanup = 0.0
        self._lock = threading.Lock()

    def hit(self, key: str) -> float | None:
        with self._lock:
            now = self._clock()
            stamps = self._hits.get(key)
            if stamps is None:
                while self._overflow and self._overflow[0] <= now - self._window:
                    self._overflow.popleft()
                if len(self._hits) >= MAX_KEYS and now >= self._next_cleanup:
                    for expired in [k for k, entries in self._hits.items() if not entries or entries[-1] <= now - self._window]:
                        del self._hits[expired]
                    self._next_cleanup = min(
                        (entries[-1] + self._window for entries in self._hits.values()),
                        default=now,
                    )
                if len(self._hits) >= MAX_KEYS:
                    # Share a bounded overflow budget instead of evicting active limits.
                    stamps = self._overflow
                else:
                    # A freed slot inherits the overflow history, so leaving overflow never resets a limit.
                    stamps = self._hits[key] = deque(self._overflow)
            while stamps and stamps[0] <= now - self._window:
                stamps.popleft()
            if len(stamps) >= self._limit:
                return max(0.0, stamps[0] + self._window - now)
            stamps.append(now)
            return None


class _LimiterState:
    enabled = True


limiter = _LimiterState()


def update_rate_limit_enabled(enabled: bool) -> None:
    limiter.enabled = enabled


def rate_limit_key(request: Request) -> str:
    if request.client is None:
        return "unknown"
    try:
        address = ip_address(request.client.host)
    except ValueError:
        return "unknown"
    if address.version == 6 and address.ipv4_mapped is not None:
        # A dual-stack socket reports IPv4 clients as ::ffff:a.b.c.d; a /64 mask would merge them all.
        return str(address.ipv4_mapped)
    if address.version == 6:
        return str(IPv6Network(f"{address}/64", strict=False))
    return str(address)


def rate_limit(limit: str, *, clock: Callable[[], float] = time.monotonic) -> Callable[[Request], Awaitable[None]]:
    match = _LIMIT.fullmatch(limit)
    if match is None or int(match[1]) < 1:
        raise ValueError(f"Invalid rate limit {limit!r}")
    count = int(match[1])
    seconds = _UNITS[match[2]]
    counter = SlidingWindow(count, seconds, clock)

    async def enforce(request: Request) -> None:
        if not limiter.enabled:
            return
        try:
            wait = counter.hit(rate_limit_key(request))
        except Exception:
            logger.exception("Rate limiter state unreadable; rejecting the request")
            raise RateLimitExceededError(seconds, limit) from None
        if wait is not None:
            raise RateLimitExceededError(max(1, math.ceil(wait)), limit)

    return enforce
