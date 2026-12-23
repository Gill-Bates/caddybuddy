<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# repositories

## Purpose
Database access layer — one repository class per aggregate, running parameterized `sqlite3` statements through `DbSession.read/write` for the models in `app/models/entities.py`. `caddy_state.py` owns the Caddy state, snapshot, version and sync-event tables used by the transaction-bound services.

## Key Files
| File | Description |
|------|-------------|
| `users.py` | `UserRepository` + `DuplicateUserError`; username/email normalization and password-hash/role validation helpers; OTP state changes are conditional atomic `UPDATE`s (enrollment only while disabled, strictly increasing TOTP counter, compare-and-swap on recovery-code hashes); the either/or rule between TOTP and email PIN lives in the same conditional `UPDATE`s (`enable_mail_pin`, `set_email`, `clear_mail_pin_for_all`). |
| `caddy_state.py` | Caddy key-value state, Caddyfile snapshots, rendered config versions and sync events for the Caddyfile and onboarding services. |
| `sites.py` | `SiteRepository` + `DuplicateSiteError` for managed `Site` records. |
| `ssllabs.py` | `SslLabsRepository` plus helpers `active_scan_cutoff` and `site_uses_https`, for SSL Labs targets/scans/rank history. |
| `passkeys.py` | `PasskeyRepository` for WebAuthn credentials and ceremony challenges. |
| `mail_pin.py` | `MailPinRepository`: one email code per account (`UNIQUE(user_id)`), request window, atomic attempt counting and conditional single-use redemption. Stores only a keyed digest. |
| `app_settings.py` | `AppSettingsRepository` for the key/value `AppSetting` table, including SQLite upsert and key validation. |
| `__init__.py` | Package exports. |

## For AI Agents

### Working In This Directory
- Repositories should raise domain-specific exceptions (e.g. `DuplicateUserError`, `DuplicateSiteError`) rather than leaking raw `IntegrityError`s to callers — see `_is_duplicate_user_integrity_error` in `users.py` for the pattern of translating DB errors.
- Keep normalization/validation of DB-bound values (usernames, emails, setting keys, password hashes) here rather than duplicating it in services.

### Testing Requirements
- See `../../tests/test_user_repository.py`, `test_site_repository.py`, `test_app_settings_repository.py`. `ssllabs.py` is covered indirectly via `tests/test_ssllabs_service.py`.

### Common Patterns
- Async methods taking a `DbSession` parameter (session lifecycle owned by the caller, typically via `app/dependencies/web.py`).
- SQLite `ON CONFLICT` upserts keep setting writes atomic. Code issuance/redemption and second-factor changes use conditional writes; retain those concurrency guards.

## Dependencies

### Internal
- `app/models/entities.py` (the entities being queried); consumed by `app/services/*`.

### External
- `sqlite3` (stdlib), `app.database.queries` row helpers.

<!-- MANUAL: -->
