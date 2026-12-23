#!/usr/bin/env python3
#
# tests/test_site_repository.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.repositories.sites import DuplicateSiteError, SiteRepository
from tests.db_support import create_test_session_factory

_DIRECTIVES = "reverse_proxy backend.example.test:443"


class SiteRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_list_all_rejects_invalid_limit(self) -> None:
        repository = SiteRepository()
        session = SimpleNamespace()
        with self.assertRaisesRegex(ValueError, "Limit must be between 1 and 500"):
            await repository.list_all(session, limit=0)


class SiteRepositoryIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        database_path = Path(self._temp_dir.name) / "sites.db"
        self.session_factory = create_test_session_factory(database_path)

    async def asyncTearDown(self) -> None:
        self.session_factory.close()
        self._temp_dir.cleanup()

    async def _create(self, session, *, name: str = "Example", domain: str = "example.com", **kwargs):
        return await SiteRepository().create(
            session,
            site_name=name,
            domain=domain,
            caddy_directives=kwargs.pop("caddy_directives", _DIRECTIVES),
            **kwargs,
        )

    async def test_domain_exists_uses_normalized_lookup(self) -> None:
        repository = SiteRepository()
        async with self.session_factory() as session:
            await self._create(session)
            await session.commit()
        async with self.session_factory() as session:
            self.assertTrue(await repository.domain_exists(session, " Example.COM. "))
            self.assertFalse(await repository.domain_exists(session, "other.example.com"))

    async def test_domain_exists_detects_overlap_in_multi_domain_rows(self) -> None:
        repository = SiteRepository()
        async with self.session_factory() as session:
            await self._create(session, domain="example.com, www.example.com")
            await session.commit()
        async with self.session_factory() as session:
            self.assertTrue(await repository.domain_exists(session, "www.example.com"))

    async def test_domain_exists_ignores_overlap_for_excluded_row(self) -> None:
        repository = SiteRepository()
        async with self.session_factory() as session:
            site = await self._create(session, domain="example.com, www.example.com")
            await session.commit()
        async with self.session_factory() as session:
            exists = await repository.domain_exists(session, "www.example.com", exclude_id=site.id)
        self.assertFalse(exists)

    async def test_create_raises_duplicate_site_error_on_collision(self) -> None:
        async with self.session_factory() as session:
            await self._create(session)
            await session.commit()
        async with self.session_factory() as session:
            with self.assertRaisesRegex(DuplicateSiteError, "Site domain already exists"):
                await self._create(session, name="Example Site", domain="Example.COM.")

    async def test_create_defaults_upstream_for_enabled_non_proxy_site(self) -> None:
        async with self.session_factory() as session:
            site = await self._create(
                session,
                name="Example Site",
                domain="Example.COM.",
                caddy_directives='respond "ok" 200',
                enabled=True,
            )
            await session.commit()
        self.assertEqual(site.upstream_url, "http://example.com")
        self.assertTrue(site.enabled)
        self.assertIsNotNone(site.id)

    async def test_create_takes_the_write_lock_before_the_duplicate_lookup(self) -> None:
        async with self.session_factory() as session:
            self.assertFalse(session.is_active)
            await self._create(session)
            self.assertTrue(session.is_active)

    async def test_non_http_transports_keep_their_directives_on_create_and_update(self) -> None:
        repository = SiteRepository()
        for index, target in enumerate(
            ("h2c://backend:8080", "unix//run/app.sock", "unix+h2c//run/grpc.sock")
        ):
            with self.subTest(target=target):
                directives = f"reverse_proxy {target}"
                domain = f"transport{index}.example.com"
                async with self.session_factory() as session:
                    site = await self._create(
                        session, domain=domain, caddy_directives=directives
                    )
                    self.assertEqual(site.upstream_url, f"http://{domain}")
                    self.assertEqual(site.caddy_directives, directives)
                    updated = f"{directives}\nencode gzip"
                    await repository.update(session, site, caddy_directives=updated)
                    await session.commit()
                async with self.session_factory() as session:
                    stored = await repository.get_by_id(session, site.id)
                    self.assertEqual(stored.caddy_directives, updated)
                    self.assertEqual(stored.upstream_url, f"http://{domain}")

    async def test_update_normalizes_and_persists_values(self) -> None:
        repository = SiteRepository()
        async with self.session_factory() as session:
            site = await self._create(session, name="Old Site", domain="old.example.com")
            updated = await repository.update(
                session,
                site,
                site_name="Example Site",
                domain=" Example.COM. ",
                caddy_directives="reverse_proxy backend.example.test:8443",
                enabled=False,
            )
            await session.commit()
        self.assertIs(updated, site)
        async with self.session_factory() as session:
            stored = await repository.get_by_id(session, site.id)
        self.assertEqual(stored.site_name, "Example Site")
        self.assertEqual(stored.domain, "example.com")
        self.assertEqual(stored.caddy_directives, "reverse_proxy backend.example.test:8443")
        self.assertEqual(stored.upstream_url, "http://backend.example.test:8443")
        self.assertFalse(stored.enabled)

    async def test_update_does_not_mutate_site_before_validation_completes(self) -> None:
        repository = SiteRepository()
        async with self.session_factory() as session:
            site = await self._create(session, name="Old Site", domain="old.example.com")
            with self.assertRaisesRegex(ValueError, "caddy_directives cannot be empty"):
                await repository.update(session, site, site_name="New Site", caddy_directives="   ")
        self.assertEqual(site.site_name, "Old Site")
        self.assertEqual(site.caddy_directives, _DIRECTIVES)

    async def test_list_all_orders_names_case_insensitively_without_nocase_collation(self) -> None:
        repository = SiteRepository()
        async with self.session_factory() as session:
            for name, domain in (
                ("Wirebuddy", "wire.example.com"),
                ("caddy", "caddy.example.com"),
                ("Docker", "docker.example.com"),
            ):
                await self._create(session, name=name, domain=domain)
            await session.commit()

        def drop_nocase_collation(connection) -> list[str]:
            # A column added by the ALTER TABLE migration has no NOCASE collation; CTAS reproduces that.
            connection.execute("CREATE TABLE caddy_sites_plain AS SELECT * FROM caddy_sites")
            connection.execute("DROP TABLE caddy_sites")
            connection.execute("ALTER TABLE caddy_sites_plain RENAME TO caddy_sites")
            rows = connection.execute("SELECT site_name FROM caddy_sites ORDER BY site_name").fetchall()
            return [row[0] for row in rows]

        async with self.session_factory() as session:
            raw_order = await session.write(drop_nocase_collation)
            await session.commit()
        self.assertEqual(raw_order, ["Docker", "Wirebuddy", "caddy"])
        async with self.session_factory() as session:
            sites = await repository.list_all(session)
        self.assertEqual([site.site_name for site in sites], ["caddy", "Docker", "Wirebuddy"])


if __name__ == "__main__":
    unittest.main()
