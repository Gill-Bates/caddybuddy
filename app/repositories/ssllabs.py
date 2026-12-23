#!/usr/bin/env python3
#
# app/repositories/ssllabs.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime, timedelta

from app.database.queries import (
    delete_row,
    fetch_all,
    fetch_one,
    insert_row,
    select_columns,
    update_row,
)
from app.database.session import DbSession
from app.models.base import encode_datetime
from app.models.entities import Site, SslLabsRankHistory, SslLabsScan, SslLabsTarget
from app.schemas.ssllabs import (
    SSLLABS_ACTIVE_SCAN_STATUSES,
    SSLLABS_EXCLUSIVE_ACTIVE_SCAN_STATUSES,
    SslLabsScanStatus,
)
from app.utils.domains import split_domain_names

ACTIVE_SCAN_STALE_AFTER = timedelta(hours=2)
_MAX_DUE_TARGET_LIMIT = 500
_TLS_OFF_RE = re.compile(r"(?im)^\s*tls\s+off\s*$")
_AUTO_HTTPS_OFF_RE = re.compile(r"(?im)^\s*auto_https\s+off\s*$")


def _require_aware_datetime(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return value


def active_scan_cutoff(now: datetime) -> datetime:
    now = _require_aware_datetime(now, name="now")
    return now - ACTIVE_SCAN_STALE_AFTER


def site_uses_https(site: Site) -> bool:
    if not getattr(site, "enabled", True):
        return False

    directives = (getattr(site, "caddy_directives", None) or "").strip()
    if not directives:
        return True

    return _TLS_OFF_RE.search(directives) is None and _AUTO_HTTPS_OFF_RE.search(directives) is None


_TARGET_COLUMNS = select_columns(SslLabsTarget)
_SCAN_COLUMNS = select_columns(SslLabsScan)
_SITE_COLUMNS = select_columns(Site)
_HISTORY_COLUMNS = select_columns(SslLabsRankHistory)


def _status_list(statuses: tuple[str, ...] | frozenset[str]) -> str:
    return ", ".join("?" for _ in statuses)


def _active_scan(connection: sqlite3.Connection, target_id: int, now: datetime | None) -> SslLabsScan | None:
    statuses = tuple(SSLLABS_ACTIVE_SCAN_STATUSES)
    sql = f"SELECT {_SCAN_COLUMNS} FROM ssllabs_scans WHERE target_id = ? AND status IN ({_status_list(statuses)})"
    params: list[object] = [target_id, *statuses]
    if now is not None:
        sql += " AND coalesce(next_poll_at, started_at) >= ?"
        params.append(encode_datetime(active_scan_cutoff(now)))
    sql += " ORDER BY started_at DESC, id DESC LIMIT 1"
    return fetch_one(connection, SslLabsScan, sql, params)


def _sync_targets(connection: sqlite3.Connection, sites: list[Site]) -> list[SslLabsTarget]:
    now = datetime.now(UTC)
    desired_keys: dict[tuple[int, str], Site] = {}
    for site in sites:
        site_id = getattr(site, "id", None)
        if site_id is None:
            continue
        if not site_uses_https(site):
            continue
        for host in split_domain_names(site.domain):
            desired_keys[(site_id, host)] = site

    existing_targets = fetch_all(connection, SslLabsTarget, f"SELECT {_TARGET_COLUMNS} FROM ssllabs_targets")
    existing_by_key = {(target.site_id, target.host): target for target in existing_targets}

    for key in sorted(desired_keys):
        if key in existing_by_key:
            continue
        site_id, host = key
        insert_row(connection, SslLabsTarget(site_id=site_id, host=host))

    for key, target in existing_by_key.items():
        if key in desired_keys:
            continue
        if _active_scan(connection, target.id, now) is not None:
            continue
        delete_row(connection, target)

    return fetch_all(
        connection,
        SslLabsTarget,
        f"SELECT {_TARGET_COLUMNS} FROM ssllabs_targets ORDER BY host ASC",
    )


def _targets_with_latest_scans(connection: sqlite3.Connection) -> list[tuple[SslLabsTarget, Site, SslLabsScan | None]]:
    pairs = connection.execute(
        "SELECT t.id AS target_id FROM ssllabs_targets t JOIN caddy_sites s ON s.id = t.site_id "
        "ORDER BY t.host ASC, s.domain ASC"
    ).fetchall()
    targets = {
        target.id: target
        for target in fetch_all(connection, SslLabsTarget, f"SELECT {_TARGET_COLUMNS} FROM ssllabs_targets")
    }
    sites = {site.id: site for site in fetch_all(connection, Site, f"SELECT {_SITE_COLUMNS} FROM caddy_sites")}
    latest_scans = {
        scan.target_id: scan
        for scan in fetch_all(
            connection,
            SslLabsScan,
            f"SELECT {_SCAN_COLUMNS} FROM ("
            f"SELECT {_SCAN_COLUMNS}, row_number() OVER ("
            "PARTITION BY target_id ORDER BY started_at DESC, id DESC) AS scan_rank FROM ssllabs_scans"
            ") WHERE scan_rank = 1",
        )
    }
    result: list[tuple[SslLabsTarget, Site, SslLabsScan | None]] = []
    for row in pairs:
        target = targets[row["target_id"]]
        result.append((target, sites[target.site_id], latest_scans.get(target.id)))
    return result


def _target_with_site(connection: sqlite3.Connection, target_id: int) -> tuple[SslLabsTarget, Site] | None:
    target = fetch_one(
        connection, SslLabsTarget, f"SELECT {_TARGET_COLUMNS} FROM ssllabs_targets WHERE id = ?", (target_id,)
    )
    if target is None:
        return None
    site = fetch_one(connection, Site, f"SELECT {_SITE_COLUMNS} FROM caddy_sites WHERE id = ?", (target.site_id,))
    return None if site is None else (target, site)


def _create_scan_if_none_active(
    connection: sqlite3.Connection,
    target: SslLabsTarget,
    status: SslLabsScanStatus,
    effective_now: datetime,
) -> SslLabsScan | None:
    if _active_scan(connection, target.id, effective_now) is not None:
        return None
    # The unique index has no age limit, so a row orphaned by a crash must be closed first.
    exclusive = tuple(SSLLABS_EXCLUSIVE_ACTIVE_SCAN_STATUSES)
    connection.execute(
        "UPDATE ssllabs_scans SET status = 'failed', error_code = 'stale_scan', "
        "error_message = ?, completed_at = ? "
        f"WHERE target_id = ? AND status IN ({_status_list(exclusive)}) "
        "AND coalesce(next_poll_at, started_at) < ?",
        (
            "Scan was abandoned and closed after exceeding the active-scan time limit.",
            encode_datetime(effective_now),
            target.id,
            *exclusive,
            encode_datetime(active_scan_cutoff(effective_now)),
        ),
    )
    scan = SslLabsScan(target_id=target.id, site_id=target.site_id, host=target.host, status=status)
    connection.execute("SAVEPOINT create_scan")
    try:
        insert_row(connection, scan)
    except sqlite3.IntegrityError:
        connection.execute("ROLLBACK TO create_scan")
        connection.execute("RELEASE create_scan")
        return None
    connection.execute("RELEASE create_scan")
    return scan


def _save(connection: sqlite3.Connection, instance: SslLabsTarget | SslLabsScan) -> None:
    update_row(connection, instance)


class SslLabsRepository:
    async def sync_targets(self, session: DbSession, sites: list[Site]) -> list[SslLabsTarget]:
        return await session.write(_sync_targets, sites)

    async def list_targets_with_latest_scans(
        self,
        session: DbSession,
    ) -> list[tuple[SslLabsTarget, Site, SslLabsScan | None]]:
        return await session.read(_targets_with_latest_scans)

    async def get_target_with_site(
        self,
        session: DbSession,
        target_id: int,
    ) -> tuple[SslLabsTarget, Site] | None:
        return await session.read(_target_with_site, target_id)

    async def get_target_by_id(self, session: DbSession, target_id: int) -> SslLabsTarget | None:
        return await session.read(
            fetch_one, SslLabsTarget, f"SELECT {_TARGET_COLUMNS} FROM ssllabs_targets WHERE id = ?", (target_id,)
        )

    async def get_scan_by_id(self, session: DbSession, scan_id: int) -> SslLabsScan | None:
        return await session.read(
            fetch_one, SslLabsScan, f"SELECT {_SCAN_COLUMNS} FROM ssllabs_scans WHERE id = ?", (scan_id,)
        )

    async def get_latest_scan_for_target(
        self,
        session: DbSession,
        target_id: int,
    ) -> SslLabsScan | None:
        return await session.read(
            fetch_one,
            SslLabsScan,
            f"SELECT {_SCAN_COLUMNS} FROM ssllabs_scans WHERE target_id = ? "
            "ORDER BY started_at DESC, id DESC LIMIT 1",
            (target_id,),
        )

    async def get_active_scan_for_target(
        self,
        session: DbSession,
        target_id: int,
        *,
        now: datetime | None = None,
    ) -> SslLabsScan | None:
        return await session.read(_active_scan, target_id, now)

    async def create_scan_if_none_active(
        self,
        session: DbSession,
        target: SslLabsTarget,
        *,
        status: SslLabsScanStatus = "queued",
        now: datetime | None = None,
    ) -> SslLabsScan | None:
        effective_now = datetime.now(UTC) if now is None else _require_aware_datetime(now, name="now")
        return await session.write(_create_scan_if_none_active, target, status, effective_now)

    async def save_target(self, session: DbSession, target: SslLabsTarget) -> None:
        """Persist the current attribute values of a target in the caller's transaction."""
        await session.write(_save, target)

    async def save_scan(self, session: DbSession, scan: SslLabsScan) -> None:
        """Persist the current attribute values of a scan in the caller's transaction."""
        await session.write(_save, scan)

    async def record_rank_history(
        self,
        session: DbSession,
        *,
        host: str,
        grade: str,
        rank: int,
        recorded_at: datetime,
    ) -> SslLabsRankHistory:
        """Append one SSL Labs grade sample to the history table.

        Staged in the caller's transaction; the caller owns the commit.
        """
        _require_aware_datetime(recorded_at, name="recorded_at")
        entry = SslLabsRankHistory(host=host, grade=grade, rank=rank, recorded_at=recorded_at)
        return await session.write(insert_row, entry)

    async def list_rank_history_since(
        self,
        session: DbSession,
        *,
        since: datetime,
    ) -> list[SslLabsRankHistory]:
        """Return rank-history samples recorded at or after ``since``.

        Ordered by host then record time so callers can bucket per host chronologically.
        """
        _require_aware_datetime(since, name="since")
        return await session.read(
            fetch_all,
            SslLabsRankHistory,
            f"SELECT {_HISTORY_COLUMNS} FROM ssllabs_rank_history WHERE recorded_at >= ? "
            "ORDER BY host ASC, recorded_at ASC, id ASC",
            (encode_datetime(since),),
        )

    async def prune_rank_history_older_than(
        self,
        session: DbSession,
        *,
        cutoff: datetime,
    ) -> int:
        """Delete rank-history samples recorded before ``cutoff``; return rows removed."""
        _require_aware_datetime(cutoff, name="cutoff")
        return await session.write(
            lambda connection: connection.execute(
                "DELETE FROM ssllabs_rank_history WHERE recorded_at < ?", (encode_datetime(cutoff),)
            ).rowcount
        )

    async def list_due_targets(
        self,
        session: DbSession,
        *,
        now: datetime,
        limit: int = 25,
    ) -> list[SslLabsTarget]:
        _require_aware_datetime(now, name="now")
        if limit < 1 or limit > _MAX_DUE_TARGET_LIMIT:
            raise ValueError(f"Limit must be between 1 and {_MAX_DUE_TARGET_LIMIT}.")
        return await session.read(
            fetch_all,
            SslLabsTarget,
            f"SELECT {_TARGET_COLUMNS} FROM ssllabs_targets WHERE schedule_frequency IS NOT NULL "
            "AND next_scheduled_at IS NOT NULL AND next_scheduled_at <= ? "
            "ORDER BY next_scheduled_at ASC, id ASC LIMIT ?",
            (encode_datetime(now), limit),
        )


ssllabs_repository = SslLabsRepository()
