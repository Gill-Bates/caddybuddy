#!/usr/bin/env python3
#
# app/repositories/sites.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import sqlite3

from app.database.queries import (
    delete_row,
    fetch_all,
    fetch_one,
    fetch_value,
    insert_row,
    select_columns,
    update_row,
)
from app.database.session import DbSession
from app.models.entities import (
    Site,
    _normalize_site_name,
    _normalize_upstream_url,
)
from app.utils.caddyfile import (
    extract_upstream_from_directives,
    normalize_caddy_directives,
)
from app.utils.domains import normalize_domain_list, split_domain_names

_MAX_LIST_LIMIT = 500
_LEGACY_UPSTREAM_PLACEHOLDER = "http://placeholder.invalid"


class DuplicateSiteError(ValueError):
    """Raised when a site domain collides with an existing row."""


_SITE_COLUMNS = select_columns(Site)


def _is_duplicate_domain_integrity_error(exc: sqlite3.IntegrityError) -> bool:
    message = str(exc).lower()
    return "unique" in message and ("caddy_sites.domain" in message or "uq_caddy_sites_domain" in message)


def _domain_exists(connection: sqlite3.Connection, domain: str, exclude_id: int | None) -> bool:
    normalized_domain = normalize_domain_list(domain)
    requested_domains = SiteRepository._domain_names(normalized_domain)
    exclusion = "" if exclude_id is None else " AND id != ?"
    params: tuple[object, ...] = (normalized_domain,) if exclude_id is None else (normalized_domain, exclude_id)
    if fetch_value(connection, f"SELECT id FROM caddy_sites WHERE domain = ?{exclusion} LIMIT 1", params) is not None:
        return True
    others = "" if exclude_id is None else " WHERE id != ?"
    rows = connection.execute(
        f"SELECT id, domain FROM caddy_sites{others} ORDER BY domain ASC",
        () if exclude_id is None else (exclude_id,),
    ).fetchall()
    return any(not requested_domains.isdisjoint(SiteRepository._domain_names(row["domain"])) for row in rows)


def _create_site(
    connection: sqlite3.Connection,
    site_name: str,
    domain: str,
    caddy_directives: str,
    enabled: bool,
) -> Site:
    normalized_site_name = _normalize_site_name(site_name)
    normalized_domain = normalize_domain_list(domain)
    if _domain_exists(connection, normalized_domain, None):
        raise DuplicateSiteError("Site domain already exists.")
    normalized_directives = normalize_caddy_directives(caddy_directives)
    if not normalized_directives:
        raise ValueError("caddy_directives cannot be empty")
    upstream_url = SiteRepository._derive_legacy_upstream_url(
        normalized_directives,
        fallback_host=split_domain_names(normalized_domain)[0],
    )
    SiteRepository._validate_enabled_upstream(upstream_url, enabled)
    site = Site(
        site_name=normalized_site_name,
        domain=normalized_domain,
        upstream_url=upstream_url,
        caddy_directives=normalized_directives,
        enabled=enabled,
    )
    try:
        return insert_row(connection, site)
    except sqlite3.IntegrityError as exc:
        if _is_duplicate_domain_integrity_error(exc):
            raise DuplicateSiteError("Site domain already exists.") from exc
        raise


def _update_site(
    connection: sqlite3.Connection,
    site: Site,
    site_name: str | None,
    domain: str | None,
    caddy_directives: str | None,
    enabled: bool | None,
) -> Site:
    next_site_name = site.site_name if site_name is None else _normalize_site_name(site_name)
    next_domain = site.domain
    next_caddy_directives = site.caddy_directives
    next_upstream_url = site.upstream_url
    next_enabled = site.enabled if enabled is None else enabled

    if domain is not None:
        normalized_domain = normalize_domain_list(domain)
        if _domain_exists(connection, normalized_domain, site.id):
            raise DuplicateSiteError("Site domain already exists.")
        next_domain = normalized_domain

    if caddy_directives is not None:
        normalized_directives = normalize_caddy_directives(caddy_directives)
        if not normalized_directives:
            raise ValueError("caddy_directives cannot be empty")
        next_caddy_directives = normalized_directives
        next_upstream_url = SiteRepository._derive_legacy_upstream_url(
            normalized_directives,
            fallback_host=split_domain_names(next_domain)[0],
        )

    SiteRepository._validate_enabled_upstream(next_upstream_url, next_enabled)
    site.site_name = next_site_name
    site.domain = next_domain
    site.caddy_directives = next_caddy_directives
    site.upstream_url = next_upstream_url
    site.enabled = next_enabled
    return _save_site(connection, site)


def _save_site(connection: sqlite3.Connection, site: Site) -> Site:
    try:
        update_row(connection, site)
    except sqlite3.IntegrityError as exc:
        if _is_duplicate_domain_integrity_error(exc):
            raise DuplicateSiteError("Site domain already exists.") from exc
        raise
    return site


def _list_sites(connection: sqlite3.Connection, limit: int | None, enabled_only: bool) -> list[Site]:
    # Explicit lower(): databases migrated via ADD COLUMN lack the NOCASE collation of site_name.
    where = " WHERE enabled = 1" if enabled_only else ""
    limit_clause = "" if limit is None else " LIMIT ?"
    return fetch_all(
        connection,
        Site,
        f"SELECT {_SITE_COLUMNS} FROM caddy_sites{where} "
        f"ORDER BY lower(site_name) ASC, lower(domain) ASC, id ASC{limit_clause}",
        () if limit is None else (limit,),
    )


class SiteRepository:
    """Persistence for managed sites: domain, upstream, Caddy directives and enabled state."""

    @staticmethod
    def _domain_names(value: str) -> set[str]:
        return set(split_domain_names(normalize_domain_list(value)))

    @staticmethod
    def _validate_enabled_upstream(upstream_url: str, enabled: bool) -> None:
        if enabled and upstream_url == _LEGACY_UPSTREAM_PLACEHOLDER:
            raise ValueError(
                "Enabled sites must define a valid upstream_url in caddy_directives. "
                "The placeholder value is not a valid upstream target."
            )

    @staticmethod
    def _derive_legacy_upstream_url(
        caddy_directives: str,
        *,
        fallback_host: str | None = None,
    ) -> str:
        extracted_upstream = extract_upstream_from_directives(caddy_directives)
        if extracted_upstream is None or extracted_upstream.startswith(
            ("h2c://", "unix/", "unix+h2c/")
        ):
            # This legacy HTTP field cannot represent every Caddy transport; directives own routing.
            if fallback_host is not None:
                return _normalize_upstream_url(f"http://{fallback_host}")
            return _LEGACY_UPSTREAM_PLACEHOLDER
        if "://" in extracted_upstream:
            return _normalize_upstream_url(extracted_upstream)
        return _normalize_upstream_url(f"http://{extracted_upstream}")

    async def count(self, session: DbSession) -> int:
        return int(await session.read(fetch_value, "SELECT count(*) FROM caddy_sites"))

    async def list_all(
        self,
        session: DbSession,
        *,
        limit: int | None = None,
        enabled_only: bool = False,
    ) -> list[Site]:
        if limit is not None and (limit < 1 or limit > _MAX_LIST_LIMIT):
            raise ValueError(f"Limit must be between 1 and {_MAX_LIST_LIMIT}.")
        return await session.read(_list_sites, limit, enabled_only)

    async def get_by_id(
        self,
        session: DbSession,
        site_id: int,
        *,
        for_update: bool = False,
    ) -> Site | None:
        sql = f"SELECT {_SITE_COLUMNS} FROM caddy_sites WHERE id = ?"
        if for_update:
            return await session.write(fetch_one, Site, sql, (site_id,))
        return await session.read(fetch_one, Site, sql, (site_id,))

    async def domain_exists(
        self,
        session: DbSession,
        domain: str,
        *,
        exclude_id: int | None = None,
    ) -> bool:
        """Check whether any requested domain is already assigned."""
        return await session.read(_domain_exists, domain, exclude_id)

    async def create(
        self,
        session: DbSession,
        *,
        site_name: str,
        domain: str,
        caddy_directives: str,
        enabled: bool = True,
    ) -> Site:
        return await session.write(_create_site, site_name, domain, caddy_directives, enabled)

    async def update(
        self,
        session: DbSession,
        site: Site,
        *,
        site_name: str | None = None,
        domain: str | None = None,
        caddy_directives: str | None = None,
        enabled: bool | None = None,
    ) -> Site:
        return await session.write(_update_site, site, site_name, domain, caddy_directives, enabled)

    async def set_maintenance_mode(self, session: DbSession, site: Site, maintenance_mode: bool) -> Site:
        site.maintenance_mode = maintenance_mode
        return await session.write(_save_site, site)

    async def delete(self, session: DbSession, site: Site) -> None:
        await session.write(delete_row, site)


site_repository = SiteRepository()
