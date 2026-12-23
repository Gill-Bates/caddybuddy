#!/usr/bin/env python3
#
# tests/test_renewal_service.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

import asyncio
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.env_overrides import ModuleEnv

_ENV = ModuleEnv(
    {
        "SECRET_KEY": "unit-test-secret-key-for-testing",
    }
)

from app.models.entities import Site
from app.services.caddy import CaddyServiceError
from app.services.certificates import (
    CertificateInfo,
    CertificateName,
    CertificateRenewalCapability,
    ParsedCertificate,
)
from app.services.renewal import (
    CertificateRenewalService,
    RenewalLockError,
    renewal_file_lock,
)


def tearDownModule() -> None:
    _ENV.restore()

class RenewalServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.session = AsyncMock()
        self.service = CertificateRenewalService(self.session)

    def test_renewal_file_lock_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_dir = Path(temp_dir) / "locks"
            scope = "concurrency-test.com"

            # A second acquisition of the held scope must fail; the managers enter left to
            # right, so it happens inside both the first lock and assertRaises.
            with (
                renewal_file_lock(lock_dir, scope),
                self.assertRaises(RenewalLockError),
                renewal_file_lock(lock_dir, scope),
            ):
                pass

    async def test_verify_renewal_success_private_domain(self) -> None:
        mock_cert = ParsedCertificate(
            path=Path("/tmp/dummy.crt"),
            dns_names=(CertificateName(value="internal.local", source="san"),),
            issued_at=datetime.now(UTC) - timedelta(days=1),
            expires_at=datetime.now(UTC) + timedelta(days=30),
            local_artifact_complete=True
        )
        
        # Mock remote checks to return remote_check_unavailable for internal.local
        private_info = CertificateInfo(
            exists=False,
            valid=False,
            status="remote_check_unavailable"
        )
        
        with (
            patch("app.services.renewal.scan_certificate_storage", return_value=([mock_cert], False)),
            patch("app.services.renewal.get_certificate_info_for_domains_remote", new_callable=AsyncMock, return_value={"internal.local": private_info}) as remote_mock,
            patch("app.services.renewal.get_certificate_info_for_domains", new_callable=AsyncMock) as combined_mock,
            patch("app.services.renewal.invalidate_certificate_cache", new_callable=AsyncMock)
        ):
            success, msg = await self.service._verify_renewal_success(["internal.local"])
            self.assertTrue(success)
            self.assertIn("Certificate artifacts were recreated", msg)
            remote_mock.assert_awaited_once_with(["internal.local"])
            combined_mock.assert_not_awaited()

    async def test_verify_renewal_success_degrades_when_remote_check_fails(self) -> None:
        mock_cert = ParsedCertificate(
            path=Path("/tmp/dummy.crt"),
            dns_names=(CertificateName(value="internal.local", source="san"),),
            issued_at=datetime.now(UTC) - timedelta(days=1),
            expires_at=datetime.now(UTC) + timedelta(days=30),
            local_artifact_complete=True,
        )

        with (
            patch("app.services.renewal.scan_certificate_storage", return_value=([mock_cert], False)),
            patch("app.services.renewal.get_certificate_info_for_domains_remote", new_callable=AsyncMock, side_effect=RuntimeError("boom")),
            patch("app.services.renewal.invalidate_certificate_cache", new_callable=AsyncMock),
        ):
            success, msg = await self.service._verify_renewal_success(["internal.local"])

        self.assertTrue(success)
        self.assertIn("could not be completed", msg)

    async def test_control_timeout_wraps_hung_operation(self) -> None:
        async def _hung_operation() -> str:
            await asyncio.sleep(0.05)
            return "done"

        with (
            patch.object(self.service.settings, "caddy_control_timeout_seconds", 0.01),
            self.assertRaises(CaddyServiceError),
        ):
            await self.service._with_control_timeout(_hung_operation(), "Caddy restart")

    async def test_execute_progress_callback(self) -> None:
        site = Site(site_name="test.com", domain="test.com", upstream_url="http://127.0.0.1", enabled=True)
        plan = CertificateRenewalCapability(
            mode="restart_repair",
            reason="local_artifact_missing",
            requires_confirmation=False,
            scope_name="test.com",
            scope_type="domain",
            wait_domains=("test.com",)
        )
        
        progress_mock = AsyncMock()
        
        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=plan)),
            patch.object(self.service, "_execute_restart_repair", new_callable=AsyncMock, return_value=(True, "recreated")) as execute_mock,
            patch("app.services.renewal.renewal_file_lock"),
        ):
            success, _msg = await self.service.execute(site, plan, progress=progress_mock)
            self.assertTrue(success)
            execute_mock.assert_called_once_with(["test.com"], progress_mock)

    async def test_execute_reports_lock_contention_but_propagates_unrelated_runtime_errors(self) -> None:
        site = Site(site_name="test.com", domain="test.com", upstream_url="http://127.0.0.1", enabled=True)
        plan = CertificateRenewalCapability(
            mode="restart_repair",
            reason="local_artifact_missing",
            requires_confirmation=False,
            scope_name="test.com",
            scope_type="domain",
            wait_domains=("test.com",),
        )

        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=plan)),
            patch(
                "app.services.renewal.renewal_file_lock",
                side_effect=RenewalLockError("Certificate renewal is already running for test.com."),
            ),
        ):
            success, message = await self.service.execute(site, plan)
        self.assertFalse(success)
        self.assertEqual(message, "Certificate renewal is already running for test.com.")

        # Any other RuntimeError is an unexpected failure and must reach the caller's
        # exception handling instead of being shown to the user as a renewal result.
        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=plan)),
            patch.object(self.service, "_execute_restart_repair", new=AsyncMock(side_effect=RuntimeError("internal"))),
            patch("app.services.renewal.renewal_file_lock"),
            self.assertRaisesRegex(RuntimeError, "internal"),
        ):
            await self.service.execute(site, plan)

    async def test_execute_progress_callback_failure_is_non_fatal(self) -> None:
        site = Site(site_name="test.com", domain="test.com", upstream_url="http://127.0.0.1", enabled=True)
        plan = CertificateRenewalCapability(
            mode="restart_repair",
            reason="local_artifact_missing",
            requires_confirmation=False,
            scope_name="test.com",
            scope_type="domain",
            wait_domains=("test.com",),
        )

        progress_mock = AsyncMock(side_effect=RuntimeError("socket closed"))
        supervisor = SimpleNamespace(
            restart=AsyncMock(return_value=SimpleNamespace(success=True, error=None)),
        )

        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=plan)),
            patch("app.services.renewal.get_caddy_supervisor", new=AsyncMock(return_value=supervisor)),
            patch.object(self.service, "_wait_for_caddy_health", new=AsyncMock(return_value=True)),
            patch.object(self.service, "_verify_renewal_success", new=AsyncMock(return_value=(True, "recreated"))),
            patch("app.services.renewal.renewal_file_lock"),
        ):
            success, msg = await self.service.execute(site, plan, progress=progress_mock)

        self.assertTrue(success)
        self.assertEqual(msg, "recreated")
        progress_mock.assert_awaited()

    async def test_execute_rejects_stale_plan(self) -> None:
        site = Site(site_name="test.com", domain="test.com", upstream_url="http://127.0.0.1", enabled=True)
        plan = CertificateRenewalCapability(
            mode="restart_repair",
            reason="local_artifact_missing",
            requires_confirmation=False,
            scope_name="test.com",
            scope_type="domain",
            wait_domains=("test.com",),
        )
        stale_plan = CertificateRenewalCapability(
            mode="artifact_purge",
            reason="standard_renewal",
            requires_confirmation=False,
            scope_name="test.com",
            scope_type="domain",
            wait_domains=("test.com",),
        )

        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=stale_plan)),
            patch.object(self.service, "_execute_restart_repair", new_callable=AsyncMock),
            patch("app.services.renewal.renewal_file_lock") as lock_mock,
        ):
            success, message = await self.service.execute(site, plan)

        self.assertFalse(success)
        self.assertIn("stale", message)
        lock_mock.assert_not_called()

    async def test_execute_uses_plan_scope_for_locking(self) -> None:
        site = Site(site_name="test.com", domain="test.com", upstream_url="http://127.0.0.1", enabled=True)
        plan = CertificateRenewalCapability(
            mode="restart_repair",
            reason="local_artifact_missing",
            requires_confirmation=False,
            scope_name="shared-cert.example.com",
            scope_type="domain",
            wait_domains=("test.com",),
        )

        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=plan)),
            patch.object(self.service, "_execute_restart_repair", new=AsyncMock(return_value=(True, "recreated"))),
            patch("app.services.renewal.renewal_file_lock") as lock_mock,
        ):
            success, msg = await self.service.execute(site, plan)

        self.assertTrue(success)
        self.assertEqual(msg, "recreated")
        lock_mock.assert_called_once()
        self.assertEqual(lock_mock.call_args.args[1], "shared-cert.example.com")

    async def test_build_plan_limits_wait_domains_and_uses_artifact_scope(self) -> None:
        site = Site(site_name="site", domain="primary.example.com, secondary.example.com", upstream_url="http://127.0.0.1", enabled=True)
        cert_info = CertificateInfo(
            exists=True,
            valid=True,
            status="valid",
            source="local",
            local_artifact_present=True,
            local_artifact_complete=True,
            artifact_scope_name="shared-cert.example.com",
        )

        plan = await self.service._evaluate_renewal_capability(site, cert_info=cert_info, fetch_if_missing=False)

        self.assertEqual(plan.mode, "artifact_purge")
        self.assertEqual(plan.scope_name, "shared-cert.example.com")
        self.assertEqual(plan.wait_domains, ("primary.example.com", "secondary.example.com"))

    async def test_build_plan_uses_restart_repair_for_incomplete_local_artifacts(self) -> None:
        site = Site(site_name="site", domain="mail.example.com", upstream_url="http://127.0.0.1", enabled=True)
        cert_info = CertificateInfo(
            exists=True,
            valid=True,
            status="valid",
            source="local",
            local_artifact_present=True,
            local_artifact_complete=False,
            artifact_scope_name="shared-cert.example.com",
        )

        plan = await self.service._evaluate_renewal_capability(site, cert_info=cert_info, fetch_if_missing=False)

        self.assertEqual(plan.mode, "restart_repair")
        self.assertEqual(plan.reason, "local_artifact_incomplete")
        self.assertEqual(plan.scope_name, "shared-cert.example.com")
        self.assertEqual(plan.wait_domains, ("mail.example.com",))

    async def test_build_plan_refuses_restart_repair_when_storage_is_unreadable(self) -> None:
        site = Site(site_name="site", domain="mail.example.com", upstream_url="http://127.0.0.1", enabled=True)
        cert_info = CertificateInfo(
            exists=True,
            valid=True,
            status="valid",
            source="remote",
            diagnostics=("storage_unavailable",),
        )

        plan = await self.service._evaluate_renewal_capability(site, cert_info=cert_info, fetch_if_missing=False)

        self.assertEqual(plan.mode, "storage_unavailable")

    async def test_build_plan_fetches_certificate_info_when_missing(self) -> None:
        site = Site(site_name="site", domain="mail.example.com", upstream_url="http://127.0.0.1", enabled=True)
        cert_info = CertificateInfo(
            exists=True,
            valid=True,
            status="valid",
            source="local",
            local_artifact_present=True,
            local_artifact_complete=True,
        )

        with patch(
            "app.services.renewal.get_certificate_info_for_domains",
            new=AsyncMock(return_value={"mail.example.com": cert_info}),
        ) as info_mock:
            plan = await self.service._evaluate_renewal_capability(site)

        info_mock.assert_awaited_once()
        self.assertEqual(plan.mode, "artifact_purge")
        self.assertEqual(plan.scope_name, "mail.example.com")

    async def test_build_plan_downgrades_forced_purge_to_api_reload_without_control_mode(self) -> None:
        site = Site(site_name="site", domain="mail.example.com", upstream_url="http://127.0.0.1", enabled=True)
        cert_info = CertificateInfo(
            exists=True,
            valid=True,
            status="valid",
            source="local",
            local_artifact_present=True,
            local_artifact_complete=True,
            artifact_scope_name="mail.example.com",
        )

        with patch.object(self.service.settings, "caddy_control_mode", "disabled"):
            plan = await self.service.build_plan(site, cert_info=cert_info, fetch_if_missing=False)

        # Without a control mode CaddyBuddy must not purge artifacts from disk; it
        # downgrades to a best-effort Admin API reload instead of disabling renewal.
        self.assertEqual(plan.mode, "api_reload")
        self.assertEqual(plan.reason, "control_mode_disabled")
        self.assertEqual(plan.scope_name, "mail.example.com")
        self.assertEqual(plan.wait_domains, ("mail.example.com",))

    async def test_build_plan_keeps_artifact_purge_with_control_mode(self) -> None:
        site = Site(site_name="site", domain="mail.example.com", upstream_url="http://127.0.0.1", enabled=True)
        cert_info = CertificateInfo(
            exists=True,
            valid=True,
            status="valid",
            source="local",
            local_artifact_present=True,
            local_artifact_complete=True,
            artifact_scope_name="mail.example.com",
        )

        with patch.object(self.service.settings, "caddy_control_mode", "docker"):
            plan = await self.service.build_plan(site, cert_info=cert_info, fetch_if_missing=False)

        self.assertEqual(plan.mode, "artifact_purge")

    async def test_wait_for_local_artifacts_uses_certificate_coverage_match(self) -> None:
        wildcard_cert = ParsedCertificate(
            path=Path("/tmp/wildcard_.example.com/cert.crt"),
            dns_names=(CertificateName(value="*.example.com", source="san"),),
            issued_at=datetime.now(UTC),
            expires_at=datetime.now(UTC),
            local_artifact_complete=True,
        )

        with patch("app.services.renewal.scan_certificate_storage", return_value=([wildcard_cert], False)):
            success = await self.service._wait_for_local_artifacts(["grafana.example.com"], timeout=0.01)

        self.assertTrue(success)

    async def test_execute_artifact_purge_aborts_when_no_artifacts_removed(self) -> None:
        plan = CertificateRenewalCapability(
            mode="artifact_purge",
            reason="standard_renewal",
            requires_confirmation=False,
            scope_name="shared-cert.example.com",
            scope_type="domain",
            wait_domains=("mail.example.com",),
        )

        with (
            patch("app.services.renewal.caddy_service.purge_certificate_artifacts", new=AsyncMock(return_value=0)),
            patch(
                "app.services.renewal.get_caddy_supervisor",
                new=AsyncMock(
                    return_value=SimpleNamespace(
                        status=AsyncMock(return_value=SimpleNamespace(success=True, status="running", error=None)),
                        reload=AsyncMock(),
                        restart=AsyncMock(),
                    )
                ),
            ) as supervisor_mock,
            patch.object(self.service, "_wait_for_local_artifacts", new=AsyncMock()) as wait_mock,
        ):
            success, message = await self.service._execute_artifact_purge(["mail.example.com"], plan, None)

        self.assertFalse(success)
        self.assertEqual(message, "Forced renewal could not proceed: no matching local certificate artifacts were removed.")
        supervisor_mock.assert_awaited_once()
        wait_mock.assert_not_awaited()

    async def test_execute_artifact_purge_aborts_before_deleting_when_supervisor_disabled(self) -> None:
        plan = CertificateRenewalCapability(
            mode="artifact_purge",
            reason="standard_renewal",
            requires_confirmation=False,
            scope_name="shared-cert.example.com",
            scope_type="domain",
            wait_domains=("mail.example.com",),
        )
        supervisor = SimpleNamespace(
            status=AsyncMock(return_value=SimpleNamespace(success=True, status="disabled", error=None)),
            reload=AsyncMock(),
            restart=AsyncMock(),
        )

        with (
            patch("app.services.renewal.caddy_service.purge_certificate_artifacts", new=AsyncMock()) as purge_mock,
            patch("app.services.renewal.get_caddy_supervisor", new=AsyncMock(return_value=supervisor)),
        ):
            success, message = await self.service._execute_artifact_purge(["mail.example.com"], plan, None)

        self.assertFalse(success)
        self.assertIn("control mode", message)
        purge_mock.assert_not_awaited()
        supervisor.reload.assert_not_awaited()
        supervisor.restart.assert_not_awaited()

    async def test_execute_api_reload_renewal_uses_admin_api_without_filesystem(self) -> None:
        site = Site(site_name="site", domain="grafana.example.com", upstream_url="http://127.0.0.1", enabled=True)
        plan = CertificateRenewalCapability(
            mode="api_reload",
            reason="control_mode_disabled",
            requires_confirmation=False,
            scope_name="grafana.example.com",
            scope_type="domain",
            wait_domains=("grafana.example.com",),
        )

        fake_client = AsyncMock()
        fake_client.health.return_value = True
        fake_client.get_config.return_value = {"apps": {}}
        fake_client.__aenter__.return_value = fake_client
        fake_client.__aexit__.return_value = None

        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=plan)),
            patch(
                "app.services.renewal.get_caddy_config",
                new=AsyncMock(return_value=SimpleNamespace(admin_url="http://localhost:2019")),
            ),
            patch("app.services.renewal.CaddyAdminClient", return_value=fake_client),
            patch("app.services.renewal.caddy_service.purge_certificate_artifacts", new=AsyncMock()) as purge_mock,
            patch("app.services.renewal.get_caddy_supervisor", new=AsyncMock()) as supervisor_mock,
            patch("app.services.renewal.invalidate_certificate_cache", new=AsyncMock()),
            patch("app.services.renewal.renewal_file_lock"),
        ):
            success, message = await self.service.execute(site, plan)

        self.assertTrue(success)
        self.assertIn("Admin API", message)
        fake_client.load_config.assert_awaited_once()
        self.assertTrue(fake_client.load_config.await_args.kwargs.get("force_reload"))
        purge_mock.assert_not_awaited()
        supervisor_mock.assert_not_awaited()

    async def test_execute_acquisition_sync_does_not_require_supervisor(self) -> None:
        site = Site(site_name="test.com", domain="test.com", upstream_url="http://127.0.0.1", enabled=True)
        plan = CertificateRenewalCapability(
            mode="acquisition_sync",
            reason="local_artifact_missing",
            requires_confirmation=False,
            scope_name="test.com",
            scope_type="domain",
            wait_domains=("test.com",),
        )

        with (
            patch.object(self.service, "build_plan", new=AsyncMock(return_value=plan)),
            patch("app.services.renewal.get_caddy_supervisor", new=AsyncMock()) as supervisor_mock,
            patch.object(self.service, "_verify_renewal_success", new=AsyncMock(return_value=(True, "ok"))),
            patch("app.services.renewal.renewal_file_lock"),
        ):
            success, message = await self.service.execute(site, plan)

        self.assertTrue(success)
        self.assertEqual(message, "ok")
        supervisor_mock.assert_not_awaited()

    async def test_artifact_purge_falls_back_to_restart_when_reload_does_not_recreate_artifacts(self) -> None:
        plan = CertificateRenewalCapability(
            mode="artifact_purge",
            reason="standard_renewal",
            requires_confirmation=False,
            scope_name="shared-cert.example.com",
            scope_type="domain",
            wait_domains=("mail.example.com",),
        )
        supervisor = SimpleNamespace(
            status=AsyncMock(return_value=SimpleNamespace(success=True, status="running", error=None)),
            reload=AsyncMock(return_value=SimpleNamespace(success=True, error=None)),
            restart=AsyncMock(return_value=SimpleNamespace(success=True, error=None)),
        )
        progress = AsyncMock()

        with (
            patch("app.services.renewal.caddy_service.purge_certificate_artifacts", new=AsyncMock(return_value=2)),
            patch("app.services.renewal.get_caddy_supervisor", new=AsyncMock(return_value=supervisor)),
            patch.object(self.service, "_wait_for_local_artifacts", new=AsyncMock(return_value=False)),
            patch.object(self.service, "_wait_for_caddy_health", new=AsyncMock(return_value=True)),
            patch.object(self.service, "_verify_renewal_success", new=AsyncMock(return_value=(True, "ok"))) as verify_mock,
        ):
            success, message = await self.service._execute_artifact_purge(["mail.example.com"], plan, progress)

        self.assertTrue(success)
        self.assertEqual(message, "ok")
        supervisor.reload.assert_awaited_once()
        supervisor.restart.assert_awaited_once()
        verify_mock.assert_awaited_once_with(["mail.example.com"])
        progress.assert_any_await("waiting_for_certificate", {})
        progress.assert_any_await("restarting_caddy", {})

    async def test_artifact_purge_restart_fallback_runs_under_control_timeout(self) -> None:
        plan = CertificateRenewalCapability(
            mode="artifact_purge",
            reason="standard_renewal",
            requires_confirmation=False,
            scope_name="shared-cert.example.com",
            scope_type="domain",
            wait_domains=("mail.example.com",),
        )
        supervisor = SimpleNamespace(
            status=AsyncMock(return_value=SimpleNamespace(success=True, status="running", error=None)),
            reload=AsyncMock(return_value=SimpleNamespace(success=True, error=None)),
            restart=AsyncMock(return_value=SimpleNamespace(success=True, error=None)),
        )
        async def _passthrough(awaitable, operation):
            return await awaitable

        with (
            patch("app.services.renewal.caddy_service.purge_certificate_artifacts", new=AsyncMock(return_value=2)),
            patch("app.services.renewal.get_caddy_supervisor", new=AsyncMock(return_value=supervisor)),
            patch.object(self.service, "_wait_for_local_artifacts", new=AsyncMock(return_value=False)),
            patch.object(self.service, "_wait_for_caddy_health", new=AsyncMock(return_value=True)),
            patch.object(self.service, "_verify_renewal_success", new=AsyncMock(return_value=(True, "ok"))),
            patch.object(self.service, "_with_control_timeout", new=AsyncMock(side_effect=_passthrough)) as timeout_mock,
        ):
            await self.service._execute_artifact_purge(["mail.example.com"], plan, AsyncMock())

        operations = [call.args[1] for call in timeout_mock.await_args_list]
        self.assertEqual(operations.count("Caddy restart"), 1)
