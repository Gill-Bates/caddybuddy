#!/usr/bin/env python3
#
# tools/prune_replaced.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Delete the Docker Hub objects a release run replaced.

Re-pointing a tag (a rebuilt version, latest, a fragment tag) leaves the previous image or
index behind as an untagged object. `snapshot FILE` records every digest the tags reach
before the run; `prune FILE` deletes those that no tag reaches any more. A digest still
reachable from any tag is never deleted. Reads IMAGE_NAME, DOCKERHUB_USERNAME and
DOCKERHUB_TOKEN from the environment.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from ci_output import REPO_URL, log, print_header
from release_newest import REPO_RE, TAG_RE, ToolError

__author__ = "Gill-Bates"
SCRIPT = Path(__file__).resolve()
HELP_URL = f"{REPO_URL}/blob/main/tools/{SCRIPT.name}"
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
ACCEPT = (
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json, "
    "application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json"
)
HOST = "registry-1.docker.io"
AUTH_HOST = "auth.docker.io"
TIMEOUT_SECONDS = 30
MAX_PAGES = 200


class Registry:
    """The three registry calls the pruning needs; tests replace this class with a fake."""

    def __init__(self, image: str, token: str) -> None:
        self.image = image
        self.token = token

    def _request(
        self, method: str, path: str, headers: dict[str, str] | None = None
    ) -> tuple[int, str, bytes]:
        connection = http.client.HTTPSConnection(HOST, timeout=TIMEOUT_SECONDS)
        try:
            connection.request(
                method,
                f"/v2/{self.image}/{path}",
                headers={"Authorization": f"Bearer {self.token}", **(headers or {})},
            )
            response = connection.getresponse()
            body = response.read()
            digest = response.getheader("Docker-Content-Digest", "") or ""
            return response.status, digest, body
        except (OSError, http.client.HTTPException) as exc:
            raise ToolError(f"{method} {path} failed: {exc}") from exc
        finally:
            connection.close()

    def list_tags(self) -> list[str]:
        tags: list[str] = []
        last = ""
        for _ in range(MAX_PAGES):
            suffix = f"&last={urllib.parse.quote(last)}" if last else ""
            status, _, body = self._request("GET", f"tags/list?n=100{suffix}")
            if status != 200:
                raise ToolError(f"listing tags failed: HTTP {status}")
            try:
                payload = json.loads(body)
            except ValueError as exc:
                raise ToolError("listing tags returned invalid JSON") from exc
            if not isinstance(payload, dict) or "tags" not in payload:
                raise ToolError("listing tags returned no tag list")
            page = payload["tags"]
            if page is None:
                page = []
            if not isinstance(page, list) or any(
                not isinstance(tag, str) or not TAG_RE.fullmatch(tag) for tag in page
            ):
                raise ToolError("listing tags returned an invalid tag list")
            if not page:
                return tags
            if page != sorted(set(page)) or (last and page[0] <= last):
                raise ToolError("listing tags did not advance in lexical order")
            tags += page
            last = page[-1]
        raise ToolError(f"More than {MAX_PAGES} tag pages; refusing to continue")

    def manifest(self, reference: str) -> tuple[int, str, dict[str, Any] | None]:
        status, digest, body = self._request(
            "GET", f"manifests/{urllib.parse.quote(reference)}", {"Accept": ACCEPT}
        )
        return status, digest, json.loads(body) if status == 200 else None

    def delete(self, digest: str) -> int:
        return self._request("DELETE", f"manifests/{digest}")[0]


def reachable(registry: Any) -> list[str]:
    """Every digest a tag reaches, parents before their children, without duplicates."""
    found: dict[str, None] = {}
    for tag in registry.list_tags():
        status, digest, body = registry.manifest(tag)
        if status != 200 or not DIGEST_RE.fullmatch(digest):
            raise ToolError(f"cannot read tag {tag}: HTTP {status}")
        found[digest] = None
        for child in (body or {}).get("manifests", []):
            found[child["digest"]] = None
    return list(found)


def prune(registry: Any, before: list[str]) -> tuple[list[str], list[str]]:
    """Delete the digests of `before` that no tag reaches now; returns (deleted, kept)."""
    invalid = [
        d for d in before if not isinstance(d, str) or not DIGEST_RE.fullmatch(d)
    ]
    if invalid:
        raise ToolError(f"invalid digest(s) in the snapshot: {invalid}")
    current = set(reachable(registry))
    deleted: list[str] = []
    kept: list[str] = []
    for digest in before:
        if digest in current:
            kept.append(digest)
            continue
        status = registry.delete(digest)
        if status not in (202, 404):
            raise ToolError(
                f"deleting {digest} failed with HTTP {status}; the step is safe to re-run"
            )
        log("info", f"{'Deleted' if status == 202 else 'Already gone:'} {digest}")
        deleted.append(digest)
    return deleted, kept


def login(image: str) -> Registry:
    """Return a registry client with a pull,delete token for the image."""
    username = os.environ.get("DOCKERHUB_USERNAME", "")
    password = os.environ.get("DOCKERHUB_TOKEN", "")
    if not username or not password:
        raise ToolError("DOCKERHUB_USERNAME and DOCKERHUB_TOKEN must be set")
    basic = base64.b64encode(f"{username}:{password}".encode()).decode()
    scope = urllib.parse.quote(f"repository:{image}:pull,delete")
    connection = http.client.HTTPSConnection(AUTH_HOST, timeout=TIMEOUT_SECONDS)
    try:
        connection.request(
            "GET",
            f"/token?service=registry.docker.io&scope={scope}",
            headers={"Authorization": f"Basic {basic}"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ToolError(f"registry token request failed: HTTP {response.status}")
        answer = json.loads(response.read())
    except (OSError, http.client.HTTPException) as exc:
        raise ToolError(f"registry token request failed: {exc}") from exc
    finally:
        connection.close()
    token = answer.get("token") if isinstance(answer, dict) else None
    if not isinstance(token, str) or not token:
        raise ToolError("registry token response holds no token")
    return Registry(image, token)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(__doc__ or "").strip().splitlines()[0]
    )
    parser.add_argument("command", choices=("snapshot", "prune"))
    parser.add_argument("file", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    print_header(SCRIPT, (__doc__ or "").strip().splitlines()[0], __author__, HELP_URL)
    args = build_parser().parse_args(argv)
    try:
        image = os.environ.get("IMAGE_NAME", "")
        if not REPO_RE.match(image):
            raise ToolError(f"IMAGE_NAME '{image}' is not a Docker Hub repository name")
        registry = login(image)
        if args.command == "snapshot":
            digests = reachable(registry)
            args.file.write_text(json.dumps(digests), encoding="utf-8")
            log("info", f"Recorded {len(digests)} digest(s) reachable from tags.")
            return 0
        before = json.loads(args.file.read_text(encoding="utf-8"))
        if not isinstance(before, list):
            raise ToolError(f"{args.file} holds no digest list")
        deleted, kept = prune(registry, before)
    except (ToolError, ValueError, OSError) as exc:
        log("error", str(exc))
        return 1
    log(
        "info",
        f"Replaced objects: {len(deleted)} deleted, {len(kept)} still referenced and kept.",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
