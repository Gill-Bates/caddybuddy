#!/usr/bin/env python3
#
# app/database/schema.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Current database schema; known upgrades are applied by database.session."""

from __future__ import annotations

TABLE_DDL: dict[str, tuple[str, ...]] = {
    "users": (
        'CREATE TABLE users (id INTEGER NOT NULL, username VARCHAR(50) COLLATE "NOCASE" NOT NULL, email VARCHAR(255), password_hash VARCHAR(512) NOT NULL, role VARCHAR(20) NOT NULL, is_active BOOLEAN NOT NULL, last_login VARCHAR(32), otp_secret TEXT, otp_enabled BOOLEAN NOT NULL, otp_recovery_codes TEXT, otp_last_verified_counter INTEGER, mail_pin_enabled BOOLEAN NOT NULL, created_at VARCHAR(32) NOT NULL, updated_at VARCHAR(32) NOT NULL, PRIMARY KEY (id), CONSTRAINT ck_users_role CHECK (role IN (\'user\', \'admin\')))',
        'CREATE UNIQUE INDEX ix_users_username ON users (username)',
        'CREATE UNIQUE INDEX ix_users_email ON users (email)',
    ),
    "caddybuddy_state": (
        'CREATE TABLE caddybuddy_state ("key" VARCHAR(100) NOT NULL, value TEXT NOT NULL, updated_at VARCHAR(32) NOT NULL, PRIMARY KEY ("key"))',
    ),
    "caddyfile_snapshots": (
        'CREATE TABLE caddyfile_snapshots (id INTEGER NOT NULL, content TEXT NOT NULL, sha256 VARCHAR(64) NOT NULL, source_path TEXT NOT NULL, created_at VARCHAR(32) NOT NULL, imported_by VARCHAR(50) NOT NULL, PRIMARY KEY (id))',
        'CREATE UNIQUE INDEX ix_caddyfile_snapshots_sha256 ON caddyfile_snapshots (sha256)',
    ),
    "caddy_config_versions": (
        'CREATE TABLE caddy_config_versions (id INTEGER NOT NULL, rendered_config TEXT NOT NULL, sha256 VARCHAR(64) NOT NULL, synced_at VARCHAR(32), created_at VARCHAR(32) NOT NULL, PRIMARY KEY (id))',
        'CREATE UNIQUE INDEX ix_caddy_config_versions_sha256 ON caddy_config_versions (sha256)',
    ),
    "caddy_sites": (
        'CREATE TABLE caddy_sites (id INTEGER NOT NULL, site_name VARCHAR(255) COLLATE "NOCASE" NOT NULL, domain TEXT NOT NULL, upstream_url TEXT NOT NULL, caddy_directives TEXT, enabled BOOLEAN NOT NULL, maintenance_mode BOOLEAN NOT NULL, created_at VARCHAR(32) NOT NULL, updated_at VARCHAR(32) NOT NULL, PRIMARY KEY (id), CONSTRAINT uq_caddy_sites_domain UNIQUE (domain))',
        'CREATE INDEX ix_caddy_sites_site_name ON caddy_sites (site_name)',
    ),
    "ssllabs_rank_history": (
        'CREATE TABLE ssllabs_rank_history (id INTEGER NOT NULL, host VARCHAR(253) NOT NULL, grade VARCHAR(8) NOT NULL, rank INTEGER NOT NULL, recorded_at VARCHAR(32) NOT NULL, PRIMARY KEY (id))',
        'CREATE INDEX ix_ssllabs_rank_history_recorded_at ON ssllabs_rank_history (recorded_at)',
        'CREATE INDEX ix_ssllabs_rank_history_host_recorded_at ON ssllabs_rank_history (host, recorded_at)',
    ),
    "app_settings": (
        'CREATE TABLE app_settings (id INTEGER NOT NULL, "key" VARCHAR(64) NOT NULL, value TEXT NOT NULL, created_at VARCHAR(32) NOT NULL, updated_at VARCHAR(32) NOT NULL, PRIMARY KEY (id), CONSTRAINT ck_app_settings_key CHECK (key IN (\'caddy_api_url\', \'caddyfile_path\', \'maintenance_page_html\', \'rate_limit_enabled\', \'ssllabs_email\', \'ssllabs_history_retention_days\', \'mail_pin_mode\', \'smtp_host\', \'smtp_port\', \'smtp_security\', \'smtp_verify_certificate\', \'smtp_username\', \'smtp_password\', \'smtp_sender_address\', \'smtp_sender_name\', \'smtp_test_fingerprint\')))',
        'CREATE UNIQUE INDEX ix_app_settings_key ON app_settings ("key")',
    ),
    "passkeys": (
        'CREATE TABLE passkeys (id INTEGER NOT NULL, user_id INTEGER NOT NULL, credential_id VARCHAR(512) NOT NULL, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL, device_name VARCHAR(100), transports TEXT, created_at VARCHAR(32) NOT NULL, last_used_at VARCHAR(32), PRIMARY KEY (id), CONSTRAINT ck_passkeys_sign_count_non_negative CHECK (sign_count >= 0), FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE)',
        'CREATE UNIQUE INDEX ix_passkeys_credential_id ON passkeys (credential_id)',
        'CREATE INDEX ix_passkeys_user_id ON passkeys (user_id)',
    ),
    "passkey_challenges": (
        "CREATE TABLE passkey_challenges (challenge VARCHAR(512) NOT NULL, ceremony VARCHAR(16) NOT NULL, user_id INTEGER, expires_at VARCHAR(32) NOT NULL, created_at VARCHAR(32) NOT NULL, PRIMARY KEY (challenge), CONSTRAINT ck_passkey_challenges_ceremony CHECK (ceremony IN ('registration', 'authentication')), FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE)",
        'CREATE INDEX ix_passkey_challenges_user_id ON passkey_challenges (user_id)',
        'CREATE INDEX ix_passkey_challenges_expires_at ON passkey_challenges (expires_at)',
    ),
    "mail_pin_challenges": (
        "CREATE TABLE mail_pin_challenges (id INTEGER NOT NULL, user_id INTEGER NOT NULL, purpose VARCHAR(16) NOT NULL, code_digest VARCHAR(128) NOT NULL, expires_at VARCHAR(32) NOT NULL, failed_attempts INTEGER NOT NULL, request_count INTEGER NOT NULL, window_started_at VARCHAR(32) NOT NULL, created_at VARCHAR(32) NOT NULL, PRIMARY KEY (id), CONSTRAINT ck_mail_pin_challenges_purpose CHECK (purpose IN ('enroll', 'login')), CONSTRAINT ck_mail_pin_challenges_failed_attempts_non_negative CHECK (failed_attempts >= 0), CONSTRAINT uq_mail_pin_challenges_user_id UNIQUE (user_id), FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE)",
        'CREATE INDEX ix_mail_pin_challenges_expires_at ON mail_pin_challenges (expires_at)',
    ),
    "caddy_sync_events": (
        "CREATE TABLE caddy_sync_events (id INTEGER NOT NULL, status VARCHAR(50) NOT NULL, config_sha256 VARCHAR(64), error TEXT, created_at VARCHAR(32) NOT NULL, PRIMARY KEY (id), CONSTRAINT ck_caddy_sync_events_status CHECK (status IN ('synced', 'sync_failed', 'validation_failed', 'no_change', 'onboarding_failed')), FOREIGN KEY(config_sha256) REFERENCES caddy_config_versions (sha256))",
        'CREATE INDEX ix_caddy_sync_events_config_sha256 ON caddy_sync_events (config_sha256)',
    ),
    "ssllabs_targets": (
        "CREATE TABLE ssllabs_targets (id INTEGER NOT NULL, site_id INTEGER NOT NULL, host VARCHAR(253) NOT NULL, schedule_frequency VARCHAR(16), next_scheduled_at VARCHAR(32), last_scan_started_at VARCHAR(32), last_scan_completed_at VARCHAR(32), created_at VARCHAR(32) NOT NULL, updated_at VARCHAR(32) NOT NULL, PRIMARY KEY (id), CONSTRAINT ck_ssllabs_targets_schedule_frequency CHECK (schedule_frequency IS NULL OR schedule_frequency IN ('weekly', 'monthly')), CONSTRAINT uq_ssllabs_targets_site_host UNIQUE (site_id, host), FOREIGN KEY(site_id) REFERENCES caddy_sites (id) ON DELETE CASCADE)",
        'CREATE INDEX ix_ssllabs_targets_host ON ssllabs_targets (host)',
        'CREATE INDEX ix_ssllabs_targets_next_scheduled_at ON ssllabs_targets (next_scheduled_at)',
        'CREATE INDEX ix_ssllabs_targets_site_id ON ssllabs_targets (site_id)',
    ),
    "ssllabs_scans": (
        "CREATE TABLE ssllabs_scans (id INTEGER NOT NULL, target_id INTEGER NOT NULL, site_id INTEGER NOT NULL, host VARCHAR(253) NOT NULL, status VARCHAR(32) NOT NULL, grade VARCHAR(8), endpoint_count INTEGER NOT NULL, started_at VARCHAR(32) NOT NULL, completed_at VARCHAR(32), next_poll_at VARCHAR(32), error_code VARCHAR(64), error_message TEXT, result_json JSON, PRIMARY KEY (id), CONSTRAINT ck_ssllabs_scans_status CHECK (status IN ('queued', 'starting', 'dns', 'in_progress', 'ready', 'error', 'failed', 'rate_limited')), CONSTRAINT ck_ssllabs_scans_endpoint_count_non_negative CHECK (endpoint_count >= 0), FOREIGN KEY(target_id) REFERENCES ssllabs_targets (id) ON DELETE CASCADE, FOREIGN KEY(site_id) REFERENCES caddy_sites (id) ON DELETE CASCADE)",
        'CREATE INDEX ix_ssllabs_scans_site_id ON ssllabs_scans (site_id)',
        'CREATE INDEX ix_ssllabs_scans_target_id ON ssllabs_scans (target_id)',
        'CREATE INDEX ix_ssllabs_scans_host ON ssllabs_scans (host)',
        'CREATE INDEX ix_ssllabs_scans_started_at ON ssllabs_scans (started_at)',
        'CREATE INDEX ix_ssllabs_scans_status ON ssllabs_scans (status)',
        "CREATE UNIQUE INDEX uq_ssllabs_scans_one_active_per_target ON ssllabs_scans (target_id) WHERE status IN ('queued', 'starting', 'dns', 'in_progress')",
    ),
}
