#!/usr/bin/env python3
#
# tools/smoke_image.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Smoke-test a locally built CaddyBuddy image against a mock Caddy admin API.
Starts the image, waits for the health endpoint, requires that no caddy binary
ships in it and that it reports the expected version.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from ci_output import REPO_URL, log, print_header

__author__ = "Gill-Bates"

SCRIPT = Path(__file__).resolve()
HELP_URL = f"{REPO_URL}/blob/main/tools/{SCRIPT.name}"
MOCK_IMAGE = "python:3.14-alpine"
HEALTH_ATTEMPTS = 45
APP_UID = 1000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,60}$")
MOCK_SERVER = (
    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
    "class H(BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        self.send_response(200)\n"
    "        self.send_header('Content-Type', 'application/json')\n"
    "        self.end_headers()\n"
    "        self.wfile.write(b'{}')\n"
    "    do_POST = do_GET\n"
    "    def log_message(self, *_):\n"
    "        pass\n"
    "HTTPServer(('0.0.0.0', 2019), H).serve_forever()\n"
)
HEALTH_PROBE = (
    "import sys, urllib.request\n"
    "r = urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)\n"
    "sys.exit(0 if r.status < 500 else 1)\n"
)
VERSION_PROBE = (
    "import json, sys, urllib.request\n"
    "r = urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)\n"
    "sys.stdout.write(json.load(r)['version'])\n"
)


class SmokeError(Exception):
    """A failed expectation; ends the run with exit code 1."""


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run one command; with check, a non-zero exit becomes a SmokeError."""
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise SmokeError(f"{args[0]} {args[1]} failed: {result.stderr.strip()}")
    return result


def wait_healthy(
    probe: Callable[[], bool],
    running: Callable[[], bool],
    attempts: int = HEALTH_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Return the second at which the probe passed; a stopped container or a timeout fails."""
    for second in range(1, attempts + 1):
        if not running():
            raise SmokeError(f"container exited during startup after {second}s")
        if probe():
            return second
        sleep(1)
    raise SmokeError(f"health check timeout after {attempts}s")


def check_version(seen: str, expected: str) -> None:
    if seen != expected:
        raise SmokeError(f"image reports version '{seen}', expected '{expected}'")


def check_no_caddy(found: bool) -> None:
    if found:
        raise SmokeError("a caddy binary must not be installed in the CaddyBuddy image")


def smoke(image: str, arch: str, platform: str, version: str) -> None:
    """Run the whole smoke test; every container, network and directory is removed again."""
    if not NAME_RE.match(arch):
        raise SmokeError(f"invalid architecture name '{arch}'")
    app, mock, network = (
        f"caddybuddy-{arch}-{role}" for role in ("app", "mock", "net")
    )
    root = Path(
        tempfile.mkdtemp(prefix=f"smoke-{arch}-", dir=os.environ.get("RUNNER_TEMP"))
    )
    try:
        (root / "data").mkdir()
        (root / "Caddyfile").write_text(
            "### MANAGED BY CADDYBUDDY ###\n", encoding="utf-8"
        )
        run("sudo", "chown", "-R", f"{APP_UID}:{APP_UID}", str(root))
        run("docker", "network", "create", network)
        run(
            "docker",
            "run",
            "-d",
            "--name",
            mock,
            "--network",
            network,
            MOCK_IMAGE,
            "python",
            "-c",
            MOCK_SERVER,
        )
        run(
            "docker",
            "run",
            "-d",
            "--name",
            app,
            "--platform",
            platform,
            "--network",
            network,
            "-e",
            "CB_SECRET_KEY=ci-smoke-test-key-not-for-production",
            "-e",
            "LOG_LEVEL=DEBUG",
            "-v",
            f"{root}/Caddyfile:/app/Caddyfile",
            "-v",
            f"{root}/data:/app/data",
            image,
        )
        log("info", "Waiting for the health endpoint")
        second = wait_healthy(
            lambda: (
                run(
                    "docker", "exec", app, "python", "-c", HEALTH_PROBE, check=False
                ).returncode
                == 0
            ),
            lambda: bool(run("docker", "ps", "-q", "-f", f"name={app}").stdout.strip()),
        )
        log("info", f"Health check passed after {second}s")
        check_no_caddy(
            run(
                "docker", "exec", app, "sh", "-c", "command -v caddy", check=False
            ).returncode
            == 0
        )
        log("info", "No caddy binary in the image")
        check_version(
            run("docker", "exec", app, "python", "-c", VERSION_PROBE).stdout, version
        )
        log("info", f"Image reports version {version}")
    except SmokeError:
        log("info", run("docker", "logs", app, check=False).stdout[-4000:])
        raise
    finally:
        run("docker", "rm", "-f", app, mock, check=False)
        run("docker", "network", "rm", network, check=False)
        run("sudo", "rm", "-rf", str(root), check=False)
        shutil.rmtree(root, ignore_errors=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(__doc__ or "").strip().splitlines()[0]
    )
    parser.add_argument("--image", required=True, help="Image ID or reference to test.")
    parser.add_argument("--arch", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--version", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    print_header(SCRIPT, (__doc__ or "").strip().splitlines()[0], __author__, HELP_URL)
    args = build_parser().parse_args(argv)
    try:
        smoke(args.image, args.arch, args.platform, args.version)
    except SmokeError as exc:
        log("error", str(exc))
        return 1
    log("info", json.dumps({"smoke": "passed", "image": args.image}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
