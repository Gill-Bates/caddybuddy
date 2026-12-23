#!/usr/bin/env python3
#
# tests/test_caddy_service.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import io
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.services.caddy import (
    CaddyAdminClient,
    CaddyService,
    CaddyServiceError,
)
from app.services.certificates import (
    certificate_info_from_dates,
    load_x509_certificate_from_path,
)


class CaddyServiceTests(unittest.IsolatedAsyncioTestCase):
    def test_path_matches_scope_requires_trusted_issuer_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cert_root = base / "certificates"
            trusted_scope = cert_root / "acme-v02.api.letsencrypt.org-directory" / "example.com"
            trusted_scope.mkdir(parents=True)
            untrusted_scope = cert_root / "backup" / "example.com"
            untrusted_scope.mkdir(parents=True)

            self.assertTrue(
                CaddyService._path_matches_scope(
                    trusted_scope,
                    "domain",
                    "example.com",
                    root=cert_root,
                    cert_root=cert_root,
                )
            )
            self.assertFalse(
                CaddyService._path_matches_scope(
                    untrusted_scope,
                    "domain",
                    "example.com",
                    root=cert_root,
                    cert_root=cert_root,
                )
            )

            acme_root = base / "acme"
            trusted_acme_scope = acme_root / "acme-v02.api.letsencrypt.org-directory" / "example.com"
            trusted_acme_scope.mkdir(parents=True)
            untrusted_acme_scope = acme_root / "backup" / "example.com"
            untrusted_acme_scope.mkdir(parents=True)

            self.assertTrue(
                CaddyService._path_matches_scope(
                    trusted_acme_scope,
                    "domain",
                    "example.com",
                    root=acme_root,
                    cert_root=cert_root,
                )
            )
            self.assertFalse(
                CaddyService._path_matches_scope(
                    untrusted_acme_scope,
                    "domain",
                    "example.com",
                    root=acme_root,
                    cert_root=cert_root,
                )
            )

    def test_certificate_info_from_dates_marks_not_yet_valid_certificates_pending(self) -> None:
        now = datetime.now(UTC)
        info = certificate_info_from_dates(now + timedelta(days=1), now + timedelta(days=31), now)

        self.assertIsNotNone(info)
        self.assertEqual(info.status, "pending")
        self.assertFalse(info.valid)

    def test_load_x509_certificate_from_path_avoids_stat_based_size_check(self) -> None:
        certificate_path = Path("/tmp/example.crt")

        with (
            patch.object(Path, "open", return_value=io.BytesIO(b"not a certificate")) as open_mock,
            patch.object(Path, "stat", side_effect=AssertionError("stat() should not be used")),
        ):
            self.assertIsNone(load_x509_certificate_from_path(certificate_path))

        open_mock.assert_called_once()

    def test_caddy_issuer_name_predicate_is_shared_with_certificate_scope_parsing(self) -> None:
        for name in ("acme", " ACME ", "acme-v02.api.letsencrypt.org-directory"):
            self.assertTrue(CaddyService._is_caddy_issuer_name(name))
        self.assertFalse(CaddyService._is_caddy_issuer_name("local"))

    async def test_validate_caddyfile_returns_api_unavailable_on_non_caddy_error(self) -> None:
        service = CaddyService()

        with patch.object(
            service,
            "adapt_caddyfile_to_json",
            new=AsyncMock(side_effect=CaddyServiceError("leaked internal detail")),
        ):
            ok, message = await service.validate_caddyfile("example.com { respond \"ok\" }")

        self.assertFalse(ok)
        self.assertIn("admin URL", message)

    async def test_validate_caddyfile_surfaces_caddy_rejection_body(self) -> None:
        service = CaddyService()
        caddy_error = "unrecognized directive: foo"

        with patch.object(
            service,
            "adapt_caddyfile_to_json",
            new=AsyncMock(
                side_effect=CaddyServiceError(
                    f"Caddy Admin API request failed with status 400. Response body: {caddy_error}"
                )
            ),
        ):
            ok, message = await service.validate_caddyfile("example.com { foo }")

        self.assertFalse(ok)
        self.assertEqual(message, caddy_error)

    async def test_adapt_caddyfile_to_json_rejects_oversized_input(self) -> None:
        service = CaddyService()
        oversized = "x" * ((512 * 1024) + 1)

        with self.assertRaisesRegex(CaddyServiceError, "byte limit"):
            await service.adapt_caddyfile_to_json(oversized)

    async def test_service_adapt_caddyfile_to_json_delegates_to_admin_api(self) -> None:
        service = CaddyService()
        settings = SimpleNamespace(caddy_api_url="http://caddy:2019", caddy_admin_timeout_seconds=4.0)

        with (
            patch("app.services.caddy.get_settings", return_value=settings),
            patch("app.services.caddy.CaddyAdminClient") as client_cls,
        ):
            client = client_cls.return_value
            client.__aenter__.return_value = client
            client.adapt_caddyfile = AsyncMock(return_value=({"apps": {}}, []))

            payload = await service.adapt_caddyfile_to_json('example.com { respond "ok" }')

        self.assertEqual(payload, {"apps": {}})
        client_cls.assert_called_once_with("http://caddy:2019", 4.0)
        client.adapt_caddyfile.assert_awaited_once_with('example.com { respond "ok" }')

    async def test_format_caddyfile_uses_local_brace_indentation(self) -> None:
        service = CaddyService()

        formatted = await service.format_caddyfile(
            'example.com {\nrespond "ok"\nhandle /api/* {\nreverse_proxy app:8000\n}\n}'
        )

        self.assertEqual(
            formatted,
            'example.com {\n\trespond "ok"\n\thandle /api/* {\n\t\treverse_proxy app:8000\n\t}\n}\n',
        )

    async def test_format_caddyfile_does_not_indent_placeholders_as_blocks(self) -> None:
        service = CaddyService()

        formatted = await service.format_caddyfile(
            "example.com {\n"
            "reverse_proxy 10.30.0.12:3000 {\n"
            "header_up X-Real-IP {remote_host}\n"
            "header_up X-Forwarded-Port {port}\n"
            "}\n"
            "}\n"
        )

        self.assertEqual(
            formatted,
            "example.com {\n"
            "\treverse_proxy 10.30.0.12:3000 {\n"
            "\t\theader_up X-Real-IP {remote_host}\n"
            "\t\theader_up X-Forwarded-Port {port}\n"
            "\t}\n"
            "}\n",
        )

    async def test_format_caddyfile_keeps_indent_after_a_nested_block_closes(self) -> None:
        service = CaddyService()

        formatted = await service.format_caddyfile(
            "example.com {\nhandle /api/* {\nreverse_proxy api:80\n} # api\nfile_server\n}\n"
        )

        self.assertEqual(
            formatted,
            "example.com {\n\thandle /api/* {\n\t\treverse_proxy api:80\n\t} # api\n\tfile_server\n}\n",
        )

    async def test_format_caddyfile_ignores_braces_in_comments_and_quoted_strings(self) -> None:
        service = CaddyService()

        formatted = await service.format_caddyfile(
            'example.com {\n# TODO {\nrespond "use {" 200\nlog\n}\nnext.example.com {\nrespond "ok"\n}\n'
        )

        self.assertEqual(
            formatted,
            'example.com {\n\t# TODO {\n\trespond "use {" 200\n\tlog\n}\nnext.example.com {\n\trespond "ok"\n}\n',
        )

    async def test_format_site_directives_removes_dummy_site_wrapper(self) -> None:
        service = CaddyService()

        formatted = await service.format_site_directives(
            'handle /api/* {\nreverse_proxy app:8000\n}'
        )

        self.assertEqual(formatted, "handle /api/* {\n\treverse_proxy app:8000\n}")

    async def test_purge_certificate_artifacts_does_not_delete_shared_parent_for_file_matches(self) -> None:
        service = CaddyService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "certificates"
            ocsp_dir = root.parent / "ocsp"
            ocsp_dir.mkdir(parents=True)
            matched_file = ocsp_dir / "example.com.ocsp"
            sibling_file = ocsp_dir / "other.example.com.ocsp"
            matched_file.write_text("matched", encoding="utf-8")
            sibling_file.write_text("sibling", encoding="utf-8")

            removed = await service.purge_certificate_artifacts("example.com", root)

            self.assertEqual(removed, 1)
            self.assertFalse(matched_file.exists())
            self.assertTrue(sibling_file.exists())

    async def test_purge_certificate_artifacts_ignores_similar_domain_prefixes(self) -> None:
        service = CaddyService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "certificates"
            target_dir = root / "acme-v02.api.letsencrypt.org-directory" / "example.com"
            similar_dir = root / "acme-v02.api.letsencrypt.org-directory" / "example.com-backup"
            ocsp_dir = root.parent / "ocsp"
            target_dir.mkdir(parents=True)
            similar_dir.mkdir(parents=True)
            ocsp_dir.mkdir(parents=True)
            (target_dir / "example.com.crt").write_text("target", encoding="utf-8")
            (similar_dir / "example.com-backup.crt").write_text("similar", encoding="utf-8")
            exact_ocsp = ocsp_dir / "example.com.ocsp"
            prefixed_ocsp = ocsp_dir / "example.com.backup.ocsp"
            exact_ocsp.write_text("ocsp", encoding="utf-8")
            prefixed_ocsp.write_text("backup", encoding="utf-8")

            removed = await service.purge_certificate_artifacts("example.com", root)

            self.assertEqual(removed, 2)
            self.assertFalse(target_dir.exists())
            self.assertFalse(exact_ocsp.exists())
            self.assertTrue(similar_dir.exists())
            self.assertTrue(prefixed_ocsp.exists())

    async def test_purge_certificate_artifacts_raises_for_unsafe_certificate_root(self) -> None:
        service = CaddyService()
        with tempfile.TemporaryDirectory() as temp_dir:
            unsafe_root = Path(temp_dir) / "not-certificates"
            unsafe_root.mkdir()

            with (
                patch("app.services.caddy.logger") as logger_mock,
                self.assertRaisesRegex(CaddyServiceError, "Unsafe Caddy certificate storage root"),
            ):
                await service.purge_certificate_artifacts("example.com", unsafe_root)

        logger_mock.warning.assert_called_once_with(
            "Refusing certificate purge: unsafe configured root %s",
            unsafe_root,
        )

    async def test_purge_certificate_artifacts_does_not_delete_same_named_files_outside_scope_directory(self) -> None:
        service = CaddyService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "certificates"
            active_dir = root / "acme-v02.api.letsencrypt.org-directory" / "example.com"
            archive_dir = root / "acme-v02.api.letsencrypt.org-directory" / "archive"
            ocsp_dir = root.parent / "ocsp"
            active_dir.mkdir(parents=True)
            archive_dir.mkdir(parents=True)
            ocsp_dir.mkdir(parents=True)
            (active_dir / "example.com.crt").write_text("active", encoding="utf-8")
            (archive_dir / "example.com.crt").write_text("archived", encoding="utf-8")
            (ocsp_dir / "example.com.ocsp").write_text("ocsp", encoding="utf-8")

            removed = await service.purge_certificate_artifacts("example.com", root)

            self.assertEqual(removed, 2)
            self.assertFalse(active_dir.exists())
            self.assertTrue(archive_dir.exists())
            self.assertTrue((archive_dir / "example.com.crt").exists())

    async def test_purge_certificate_artifacts_skips_inaccessible_roots(self) -> None:
        service = CaddyService()
        root = Path("/var/lib/caddy/.local/share/caddy/certificates")

        def fake_exists(path: Path) -> bool:
            if path == root:
                raise PermissionError("denied")
            return False

        with (
            patch("app.services.caddy.Path.exists", autospec=True, side_effect=fake_exists),
            patch("app.services.caddy.logger") as logger_mock,
        ):
            removed = await service.purge_certificate_artifacts("example.com", root)

        self.assertEqual(removed, 0)
        logger_mock.warning.assert_called_once_with(
            "Skipping inaccessible Caddy certificate storage root: %s",
            root,
        )

    async def test_purge_certificate_artifacts_aborts_when_root_traversal_fails(self) -> None:
        service = CaddyService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "certificates"
            root.mkdir(parents=True)

            with (
                patch("app.services.caddy.Path.rglob", side_effect=OSError("simulated traversal failure")),
                self.assertRaisesRegex(CaddyServiceError, "Could not scan certificate storage root"),
            ):
                await service.purge_certificate_artifacts("example.com", root)

    async def test_purge_certificate_artifacts_aborts_when_scan_limit_is_exceeded(self) -> None:
        service = CaddyService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "certificates"
            root.mkdir(parents=True)
            for index in range(4):
                (root / f"file-{index}.txt").write_text("x", encoding="utf-8")

            with (
                patch("app.services.caddy._MAX_CERT_PURGE_SCAN_PATHS", 2),
                self.assertRaisesRegex(CaddyServiceError, "scan limit exceeded"),
            ):
                await service.purge_certificate_artifacts("example.com", root)

    async def test_admin_client_rejects_hosts_outside_the_configured_admin_hosts(self) -> None:
        client = CaddyAdminClient("http://example.com:2019", 1.0)

        with self.assertRaisesRegex(CaddyServiceError, "not allowed"):
            await client.get_config()


if __name__ == "__main__":
    unittest.main()
