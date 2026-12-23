#!/usr/bin/env python3
#
# app/utils/banner.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Startup banner helpers for CaddyBuddy."""

import fcntl
import os
import tempfile
import time
from pathlib import Path

from gillbates_logging import print_app_banner

from app.services.about import GITHUB_REPO
from app.utils.version import get_version

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_BUILD_INFO_FILE = _PROJECT_ROOT / "BUILD_INFO"
_BANNER_DEDUP_WINDOW_SECONDS = 30.0
_LOCK_FLAGS = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
_LOCK_MODE = 0o600


def _lock_file_path() -> Path:
    """Return the per-user lock file path used for banner deduplication."""
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    base_dir = Path(runtime_dir) if runtime_dir else Path(tempfile.gettempdir())
    return base_dir / f"caddybuddy_banner_{os.getuid()}.lock"


_BANNER_LOCK_FILE = _lock_file_path()


def _read_text(path: Path, default: str) -> str:
    """Return stripped file contents, or ``default`` if unreadable or empty."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return default
    return text or default


def _load_version_info() -> tuple[str, str]:
    """Return version and git commit short hash for the startup banner."""
    version = get_version()
    build_info_raw = _read_text(_BUILD_INFO_FILE, "")
    
    git_sha = ""
    for line in build_info_raw.splitlines():
        if line.startswith("GIT_SHA="):
            git_sha = line.split("=", 1)[1].strip()[:7]
            break
    
    return version, git_sha or "dev"


def print_banner() -> None:
    """Print the CaddyBuddy startup banner followed by the release notice, if any."""
    version, git_short = _load_version_info()
    ascii_art = r"""
               _     _       _               _     _       
  ___ __ _  __| | __| |_   _| |__  _   _  __| | __| |_   _ 
 / __/ _` |/ _` |/ _` | | | | '_ \| | | |/ _` |/ _` | | | |
| (_| (_| | (_| | (_| | |_| | |_) | |_| | (_| | (_| | |_| |
 \___\__,_|\__,_|\__,_|\__, |_.__/ \__,_|\__,_|\__,_|\__, |
                       |___/                         |___/ 
""".strip("\n")
    # A cosmetic banner must not take the server down when stdout is unwritable.
    try:
        print_app_banner(
            ascii_art,
            "Manage Caddy with ease.",
            version=version,
            git_sha=git_short,
            notes=[f"(C) 2026 Gill-Bates (https://github.com/{GITHUB_REPO})"],
            release_repo=None if version == "dev" else GITHUB_REPO,
        )
    except (OSError, ValueError):
        pass


def print_banner_once() -> None:
    """Print the startup banner at most once per process tree.

    Uses an exclusive POSIX file lock so only one worker prints the
    banner during a clustered multi-process startup on Linux.
    """
    process_tree_id = str(os.getppid())

    try:
        fd = os.open(_BANNER_LOCK_FILE, _LOCK_FLAGS, _LOCK_MODE)
    except OSError:
        print_banner()
        return

    try:
        # A lock file pre-created by another user in a shared temp dir could be held forever.
        if os.fstat(fd).st_uid != os.getuid():
            print_banner()
            return
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            content = os.read(fd, 64).decode("utf-8", errors="ignore").strip()
            stored_process_tree_id, _, stored_timestamp_text = content.partition(":")

            try:
                stored_timestamp = float(stored_timestamp_text) if stored_timestamp_text else 0.0
            except ValueError:
                stored_timestamp = 0.0

            now = time.time()
            if (
                stored_process_tree_id == process_tree_id
                and (now - stored_timestamp) < _BANNER_DEDUP_WINDOW_SECONDS
            ):
                return

            print_banner()

            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, f"{process_tree_id}:{now}".encode())
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
