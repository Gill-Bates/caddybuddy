#!/usr/bin/env python3
#
# app/services/caddy.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from gillbates_caddy2_client import AdaptResult, CaddyAdminError
from gillbates_caddy2_client import CaddyAdminClient as _AdminClient

from app.config.settings import get_settings
from app.services.certificates import is_caddy_issuer_name
from app.utils.admin_targets import ALLOWED_ADMIN_HOSTS
from app.utils.caddyfile import caddy_syntax_text

_MAX_CADDYFILE_BYTES = 512 * 1024
_MAX_CERT_PURGE_SCAN_PATHS = 20_000


logger = logging.getLogger(__name__)

# One exception type for the library client and the services built on it, so a single
# `except CaddyServiceError` covers both.
CaddyServiceError = CaddyAdminError


class CaddyAdminClient(_AdminClient):
    """Library admin client bound to the hosts CaddyBuddy trusts as admin targets."""

    def __init__(self, base_url: str, timeout_seconds: float) -> None:
        super().__init__(
            base_url,
            timeout_seconds,
            allowed_hosts=ALLOWED_ADMIN_HOSTS,
            max_caddyfile_bytes=_MAX_CADDYFILE_BYTES,
        )


def _validate_caddyfile_size(caddyfile: str) -> None:
    if len(caddyfile.encode("utf-8")) > _MAX_CADDYFILE_BYTES:
        raise CaddyServiceError(f"Caddyfile exceeds the {_MAX_CADDYFILE_BYTES} byte limit.")


class CaddyService:
    @staticmethod
    def _caddy_scope_name(scope_type: Literal["domain", "wildcard"], scope_name: str) -> str:
        """Return the on-disk storage name Caddy uses for a scope.

        Caddy stores "*.example.com" under the directory "wildcard_.example.com"
        and a plain domain under its bare name.
        """
        normalized = scope_name.strip().lower()
        if not normalized:
            return ""
        if scope_type == "wildcard":
            if not normalized.startswith("*."):
                normalized = f"*.{normalized.lstrip('*.')}"
            return normalized.replace("*", "wildcard_")
        return normalized.removeprefix("*.")

    @staticmethod
    def _is_caddy_issuer_name(value: str) -> bool:
        return is_caddy_issuer_name(value)

    @staticmethod
    def _path_matches_scope(
        path: Path,
        scope_type: Literal["domain", "wildcard"],
        scope_name: str,
        *,
        root: Path,
        cert_root: Path,
    ) -> bool:
        """Match only the well-known Caddy storage layouts for a given scope.

        Matching is anchored to the storage root and its expected depth so a
        same-named backup/archive directory elsewhere under the root is never
        a deletion target.
        """
        expected_scope = CaddyService._caddy_scope_name(scope_type, scope_name)
        if not expected_scope:
            return False

        try:
            rel_parts = tuple(part.strip().lower() for part in path.relative_to(root).parts)
        except ValueError:
            return False
        if not rel_parts:
            return False

        root_name = root.name.lower()
        if root == cert_root:
            # certificates/<issuer>/<scope>/
            return (
                path.is_dir()
                and len(rel_parts) == 2
                and CaddyService._is_caddy_issuer_name(rel_parts[0])
                and rel_parts[1] == expected_scope
            )
        if root_name == "ocsp":
            # ocsp/<scope>.ocsp
            return path.is_file() and len(rel_parts) == 1 and rel_parts[0] == f"{expected_scope}.ocsp"
        if root_name == "acme":
            # acme account/order storage: only delete scope directories.
            return (
                path.is_dir()
                and len(rel_parts) == 2
                and CaddyService._is_caddy_issuer_name(rel_parts[0])
                and rel_parts[1] == expected_scope
            )
        return False

    @staticmethod
    def _prune_duplicate_paths(paths: Iterable[Path]) -> list[Path]:
        unique_paths = sorted(set(paths), key=lambda item: (len(item.parts), str(item)))
        pruned: list[Path] = []
        for candidate in unique_paths:
            if any(candidate == parent or candidate.is_relative_to(parent) for parent in pruned):
                continue
            pruned.append(candidate)
        return pruned

    _MIN_CERT_ROOT_DEPTH = 4

    @staticmethod
    def _resolve_certificate_root(certificates_path: Path) -> Path:
        root = certificates_path.expanduser().resolve(strict=False)
        if root.name != "certificates" or len(root.parts) < CaddyService._MIN_CERT_ROOT_DEPTH:
            raise CaddyServiceError(f"Unsafe Caddy certificate storage root: {root}")
        return root

    @staticmethod
    def _is_within_any_root(path: Path, roots: tuple[Path, ...]) -> bool:
        resolved = path.resolve(strict=False)
        return any(resolved == root or resolved.is_relative_to(root) for root in roots)

    @staticmethod
    def _remove_paths(paths: Iterable[Path], *, allowed_roots: tuple[Path, ...] | None = None) -> int:
        # Validate every path before deleting any, so a single out-of-root path
        # cannot leave a partial deletion behind.
        path_list = list(paths)
        if allowed_roots is not None:
            for path in path_list:
                if not CaddyService._is_within_any_root(path, allowed_roots):
                    raise CaddyServiceError(f"Refusing to delete outside certificate roots: {path}")

        removed = 0
        for path in path_list:
            if not path.exists() and not path.is_symlink():
                continue
            try:
                if path.is_symlink():
                    path.unlink()
                elif path.is_dir():
                    shutil.rmtree(path, ignore_errors=False)
                else:
                    path.unlink(missing_ok=True)
            except PermissionError as exc:
                logger.error("Permission denied deleting certificate artifact %s: %s", path, exc)
                raise CaddyServiceError(
                    "Cannot delete certificate artifacts: CaddyBuddy has read-only access to "
                    "Caddy's certificate storage. Grant the CaddyBuddy user write access to the "
                    "mounted storage (or run Caddy and CaddyBuddy under a shared UID/group) so "
                    "forced renewal can purge and re-request certificates."
                ) from exc
            except OSError as exc:
                logger.error("Failed deleting certificate artifact %s: %s", path, exc)
                raise CaddyServiceError(f"Failed to delete certificate artifact: {path}") from exc
            removed += 1
        return removed

    async def purge_certificate_artifacts(
        self,
        domain: str,
        certificates_path: Path | None,
        *,
        scope_type: Literal["domain", "wildcard"] = "domain",
        scope_name: str | None = None,
    ) -> int:
        """Delete host-specific certificate artifacts from Caddy's file-system storage."""
        normalized_scope_name = (scope_name or domain).strip().lower()
        if not normalized_scope_name or certificates_path is None:
            return 0

        try:
            cert_root = self._resolve_certificate_root(certificates_path)
        except CaddyServiceError:
            logger.warning("Refusing certificate purge: unsafe configured root %s", certificates_path)
            raise

        roots = [cert_root, cert_root.parent / "acme", cert_root.parent / "ocsp"]
        resolved_roots = tuple(r.resolve(strict=False) for r in roots)

        def collect_matches() -> list[Path]:
            matches: list[Path] = []
            checked = 0
            any_root_seen = False
            skipped_inaccessible = False
            for root in roots:
                try:
                    exists = root.exists()
                except PermissionError:
                    any_root_seen = True
                    skipped_inaccessible = True
                    logger.warning("Skipping inaccessible Caddy certificate storage root: %s", root)
                    continue
                except OSError as exc:
                    raise CaddyServiceError(f"Could not scan certificate storage root: {root}") from exc

                if not exists:
                    continue
                any_root_seen = True
                try:
                    for path in root.rglob("*"):
                        checked += 1
                        if checked > _MAX_CERT_PURGE_SCAN_PATHS:
                            raise CaddyServiceError("Certificate storage scan limit exceeded.")
                        if not self._path_matches_scope(
                            path,
                            scope_type,
                            normalized_scope_name,
                            root=root,
                            cert_root=cert_root,
                        ):
                            continue
                        matches.append(path)
                except OSError as exc:
                    raise CaddyServiceError(f"Could not scan certificate storage root: {root}") from exc
            if not any_root_seen:
                logger.warning(
                    "No accessible certificate storage roots found for domain '%s'. "
                    "Configured path: %s. If running in Docker, mount the Caddy "
                    "certificate storage into the container and set CB_CADDY_CERTIFICATES_PATH.",
                    normalized_scope_name,
                    cert_root,
                )
            pruned = self._prune_duplicate_paths(matches)
            # A permission-denied root plus matches elsewhere would be a partial purge;
            # refuse rather than delete only some of the scope's artifacts.
            if skipped_inaccessible and pruned:
                raise CaddyServiceError(
                    "Refusing partial certificate purge: some storage roots were inaccessible."
                )
            return pruned

        matched_paths = await asyncio.to_thread(collect_matches)
        if not matched_paths:
            return 0
        return await asyncio.to_thread(self._remove_paths, matched_paths, allowed_roots=resolved_roots)

    async def adapt_caddyfile_to_json(
        self,
        caddyfile: str,
        *,
        admin_url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        config, _warnings = await self._adapt_caddyfile_raw(
            caddyfile, admin_url=admin_url, timeout_seconds=timeout_seconds
        )
        return config

    async def adapt_caddyfile_to_json_with_format_check(
        self,
        caddyfile: str,
        *,
        admin_url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Return (adapted_config, has_format_warning)."""
        config, warnings = await self._adapt_caddyfile_raw(
            caddyfile, admin_url=admin_url, timeout_seconds=timeout_seconds
        )
        return config, AdaptResult(config, warnings).has_format_warning

    async def _adapt_caddyfile_raw(
        self,
        caddyfile: str,
        *,
        admin_url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        _validate_caddyfile_size(caddyfile)
        settings = get_settings()
        base_url = admin_url or settings.caddy_api_url
        timeout = timeout_seconds or settings.caddy_admin_timeout_seconds
        async with CaddyAdminClient(base_url, timeout) as client:
            return await client.adapt_caddyfile(caddyfile)

    async def validate_caddyfile(self, caddyfile: str, *, admin_url: str | None = None) -> tuple[bool, str]:
        """Validate a Caddyfile without deploying.

        Returns:
            Tuple of (valid, message).
            On success: (True, "Configuration is valid")
            On failure: (False, error_message)
        """
        try:
            await self.adapt_caddyfile_to_json(caddyfile, admin_url=admin_url)
            return True, "Configuration is valid"
        except CaddyServiceError as exc:
            msg = str(exc)
            if "request failed with status" in msg and "Response body:" in msg:
                # Caddy rejected the Caddyfile — surface its error message.
                body = msg[msg.index("Response body:") + len("Response body: "):]
                logger.warning("Caddyfile rejected by Caddy: %s", body)
                return False, body
            logger.warning("Caddyfile validation failed: %s", exc)
            return False, "Caddy Admin API unavailable. Check your admin URL in Settings."

    async def format_caddyfile(self, caddyfile: str) -> str:
        """Format a Caddyfile with a deterministic local UI formatter.

        Returns:
            Formatted Caddyfile content with proper indentation.

        Raises:
            CaddyServiceError: If formatting fails.
        """
        _validate_caddyfile_size(caddyfile)
        # Not a full Caddy formatter; it only normalizes indentation for UI editing.
        return self._format_caddyfile_locally(caddyfile)

    async def format_site_directives(self, directives: str) -> str:
        """Format Caddy directives (site block content) with the local UI formatter.

        Wraps directives in a dummy site block, formats, and extracts the result.

        Returns:
            Formatted directives with proper indentation stripped.

        Raises:
            CaddyServiceError: If formatting fails.
        """
        trimmed = directives.strip()
        if not trimmed:
            return ""

        wrapper = f"format.example {{\n{trimmed}\n}}"
        formatted_full = await self.format_caddyfile(wrapper)

        lines = formatted_full.strip().splitlines()
        if len(lines) < 2:
            return trimmed

        inner_lines = lines[1:-1] if lines[-1].strip() == "}" else lines[1:]

        # Caddy indents with tabs.
        result_lines: list[str] = []
        for line in inner_lines:
            if line.startswith("\t"):
                result_lines.append(line[1:])
            elif line.startswith("    "):
                result_lines.append(line[4:])
            else:
                result_lines.append(line)

        return "\n".join(result_lines).strip()

    @staticmethod
    def _format_caddyfile_locally(caddyfile: str) -> str:
        lines: list[str] = []
        indent = 0

        for raw_line in caddyfile.strip().splitlines():
            stripped = raw_line.strip()
            if not stripped:
                lines.append("")
                continue

            syntax = caddy_syntax_text(stripped)
            if syntax.startswith("}"):
                # Outdent this line itself; the brace is consumed so it is not counted twice.
                indent = max(0, indent - 1)
                syntax = syntax[1:]

            lines.append(("\t" * indent) + stripped)
            indent = max(0, indent + syntax.count("{") - syntax.count("}"))

        return "\n".join(lines).strip() + ("\n" if lines else "")


caddy_service = CaddyService()
