#!/usr/bin/env python3
#
# app/services/about.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""About page data: runtime metadata, dependencies, changelog, and GitHub update checks."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import TypedDict

import markdown as _markdown
import nh3
from gillbates_github_release_checker import (
    ReleaseCheckError,
    ReleaseHttpStatusError,
    ReleaseNetworkError,
    fetch_latest_release,
    is_newer,
)

from app.config.settings import get_settings
from app.services.build_info import get_build_info

logger = logging.getLogger(__name__)

GITHUB_REPO = "Gill-Bates/caddybuddy"

# Dependencies surfaced on the About page (PyPA-normalized names resolved below).
_KEY_PACKAGES = (
    "bcrypt", "cryptography", "fastapi", "gillbates-sqlite-toolkit", "httpx2", "itsdangerous",
    "jinja2", "markdown", "nh3", "pydantic", "pydantic-settings",
    "python-multipart", "qrcode", "uvicorn",
)

# Allowed HTML tags/attrs for sanitized changelog rendering.
_CHANGELOG_ALLOWED_TAGS = {
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr",
    "ul", "ol", "li", "a", "strong", "em", "b", "i",
    "code", "pre", "blockquote", "table", "thead", "tbody",
    "tr", "th", "td", "dl", "dt", "dd", "abbr", "sup", "sub",
    "details", "summary",
}
_CHANGELOG_ALLOWED_ATTRS = {
    "a": {"href", "title"},
    "abbr": {"title"},
    "details": {"open"},
}

# Update-check result is cached for one hour to avoid hammering the GitHub API.
_UPDATE_CHECK_TTL_SECONDS = 3600
_UPDATE_CHECK_TIMEOUT_SECONDS = 10.0
# GitHub allows 60 unauthenticated requests per hour and IP.
_UPDATE_CHECK_FORCE_INTERVAL_SECONDS = 60
_UPDATE_CHECK_RATE_LIMIT_BACKOFF_SECONDS = 900
_update_check_cache: UpdateInfo | None = None
_update_check_time: float = 0.0
_update_check_force_after: float = 0.0
_update_check_blocked_until: float = 0.0
_update_check_lock = threading.Lock()


class UpdateInfo(TypedDict):
    """GitHub release update-check result."""

    update_available: bool
    current_version: str
    latest_version: str | None
    release_url: str | None
    published_at: str | None
    error: str | None


def _resolve_dependencies() -> list[tuple[str, str]]:
    """Resolve installed versions for the key packages shown on the About page."""
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as get_pkg_version

    dependencies: list[tuple[str, str]] = []
    for pkg_name in _KEY_PACKAGES:
        try:
            resolved = get_pkg_version(pkg_name)
        except PackageNotFoundError:
            resolved = "?"
        dependencies.append((pkg_name, resolved))
    dependencies.sort(key=lambda item: item[0].lower())
    return dependencies


def _render_changelog() -> str:
    """Render CHANGELOG.md to sanitized HTML."""
    changelog_path = get_settings().base_dir / "CHANGELOG.md"
    try:
        raw = changelog_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "<p>Changelog not found.</p>"
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Failed to read changelog: %s", exc)
        return "<p>Failed to read changelog.</p>"

    try:
        rendered = _markdown.markdown(raw, extensions=["extra", "sane_lists"])
    except (ValueError, TypeError, RecursionError) as exc:
        logger.warning("Failed to render changelog: %s", exc)
        return "<p>Changelog could not be rendered.</p>"

    return nh3.clean(
        rendered,
        tags=_CHANGELOG_ALLOWED_TAGS,
        attributes=_CHANGELOG_ALLOWED_ATTRS,
        url_schemes={"http", "https", "mailto"},
        strip_comments=True,
    )


def _get_configured_timezone() -> str:
    """Resolve the display timezone: TZ env, /etc/timezone, /etc/localtime, else local time."""
    tz_name = os.getenv("TZ", "").strip()
    if tz_name:
        return tz_name

    try:
        tz_text = Path("/etc/timezone").read_text(encoding="utf-8").strip()
        if tz_text:
            return tz_text
    except OSError:
        pass

    try:
        localtime_path = Path("/etc/localtime").resolve()
        zoneinfo_root = Path("/usr/share/zoneinfo")
        if zoneinfo_root in localtime_path.parents:
            return str(localtime_path.relative_to(zoneinfo_root))
    except OSError:
        pass

    return "System local time"


@lru_cache(maxsize=1)
def _get_about_data() -> dict[str, object]:
    """Build and cache About page data for the process lifetime.

    Performs blocking file reads; always reach it via :func:`get_about_data` so the
    event loop is not blocked and concurrent first-load requests do not duplicate work.
    Callers must treat the returned mapping as read-only.
    """
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    build_info = get_build_info()
    return {
        "version": build_info["version"],
        "commit": build_info["commit"],
        "python_version": python_version,
        "timezone": _get_configured_timezone(),
        "dependencies": _resolve_dependencies(),
        "changelog_html": _render_changelog(),
    }


_about_data_lock = asyncio.Lock()


async def get_about_data() -> dict[str, object]:
    """Return a fresh copy of cached About page data without blocking the event loop."""
    if _get_about_data.cache_info().currsize > 0:
        data = _get_about_data()
    else:
        async with _about_data_lock:
            data = await asyncio.to_thread(_get_about_data)
    return {**data, "dependencies": list(data["dependencies"])}


def _check_for_updates_blocking(force: bool) -> UpdateInfo:
    """Query GitHub for the latest release (blocking; cached and throttled)."""
    global _update_check_cache, _update_check_time, _update_check_force_after, _update_check_blocked_until

    current_version = get_build_info()["version"]
    # Held across the request so that concurrent clicks cannot each reach GitHub.
    with _update_check_lock:
        now = time.monotonic()
        if _update_check_cache is not None:
            fresh = now - _update_check_time < _UPDATE_CHECK_TTL_SECONDS
            throttled = now < _update_check_force_after if force else fresh
            if throttled or now < _update_check_blocked_until:
                return _update_check_cache

        result: UpdateInfo = {
            "update_available": False,
            "current_version": current_version,
            "latest_version": None,
            "release_url": None,
            "published_at": None,
            "error": None,
        }

        if current_version == "dev":
            result["error"] = "Development version - update check disabled"
        else:
            _update_check_force_after = now + _UPDATE_CHECK_FORCE_INTERVAL_SECONDS
            try:
                release = fetch_latest_release(
                    GITHUB_REPO,
                    user_agent=f"CaddyBuddy/{current_version}",
                    timeout=_UPDATE_CHECK_TIMEOUT_SECONDS,
                )
                result["latest_version"] = release.version
                result["release_url"] = release.html_url
                result["published_at"] = release.published_at
                if is_newer(current_version, release.version):
                    result["update_available"] = True
                    logger.info("Update available: %s -> %s", current_version, release.version)
            except ReleaseHttpStatusError as exc:
                result["error"] = f"GitHub API error: {exc.status}"
                logger.warning("Update check failed: %s", exc)
                if exc.status in (403, 429):
                    backoff = exc.retry_after
                    if backoff is None:
                        backoff = _UPDATE_CHECK_RATE_LIMIT_BACKOFF_SECONDS
                    _update_check_blocked_until = time.monotonic() + backoff
            except ReleaseNetworkError as exc:
                if isinstance(exc.__cause__, TimeoutError):
                    result["error"] = "Connection timeout"
                else:
                    result["error"] = f"Network error: {exc}"
            except ReleaseCheckError as exc:
                result["error"] = f"Invalid response: {exc}"
                logger.warning("Update check failed: %s", exc)
        # A transient failure must not replace a known good result.
        if result["error"] is not None and _update_check_cache is not None and _update_check_cache["error"] is None:
            return _update_check_cache
        _update_check_cache = result
        _update_check_time = time.monotonic()
    return result


async def check_for_updates(force: bool = False) -> UpdateInfo:
    """Return GitHub update-check info without blocking the event loop."""
    return await asyncio.to_thread(_check_for_updates_blocking, force)
