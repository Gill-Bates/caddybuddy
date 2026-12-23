<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# services

## Purpose
Business logic layer, sitting between `app/routers/*` and persistence/integration boundaries. This is where Caddy process control, the onboarding wizard, certificate inspection, SSL Labs scanning, and dashboard aggregation live.

## Key Files
| File | Description |
|------|-------------|
| `caddy_onboarding.py` | First-run Caddy onboarding wizard service. Drives the multi-step flow behind `app/routers/ui/onboarding.py`; check `../../tests/test_caddy_onboarding.py` and `test_caddy_onboarding_flow.py` before changing behavior. |
| `caddy.py` | Core Caddy control/integration logic (status, Admin API interaction). |
| `caddyfile_manager.py` | Reading/writing/validating the managed Caddyfile, snapshotting, and versioning. |
| `ssllabs.py` | SSL Labs API integration: scan scheduling, polling, result ingestion, rank history. See `../../tests/test_ssllabs_service.py`. |
| `certificates.py` | Certificate inspection (expiry, issuer, chain status) used by the sites/dashboard UI. |
| `dashboard.py` | Aggregates metrics shown on the dashboard/home page and its API endpoint. |
| `renewal.py` | Certificate renewal orchestration. |
| `supervisor.py` | Disabled/systemd/Docker/script runtime-control adapters for Caddy restart, reload and status; subprocess timeout or cancellation kills and waits for the child. This is not a persistent process watchdog. |
| `events.py` | In-memory event bus for broadcasting resource changes to connected clients via Server-Sent Events; see module docstring for subscribe/publish semantics. Single-process only. |
| `auth.py` | Authentication logic (credential verification, session bootstrap) backing `app/routers/ui/auth.py`, plus TOTP enrollment/verification: Fernet encryption of OTP secrets and recovery-code keys are derived from the password pepper (falling back to `SECRET_KEY` when no pepper is configured), replay protection via the stored counter (`last_step`) and conditional repository counter updates; recovery codes in the legacy digest format stay valid, each once. It also holds the email-PIN and SMTP-password keys, `required_second_factor` (the one decision point: TOTP, email PIN or none) and `SecondFactorConflictError`. |
| `mail_pin.py` | Email-PIN flows on top of `gillbates-auth-toolkit`: issue/check codes (6 digits, 10 min, 5 attempts, 5 requests per 15 min), second-factor start with synchronous send, passwordless request sent after the response (`send_login_code`) and verification with equal work for every identifier, enrollment. Never logs a code. |
| `mail_settings.py` | SMTP settings stored in the DB (password Fernet-encrypted), validation, test mail and its fingerprint, mode changes, and delivery through `gillbates-smtp-client` with fixed error categories. `MailPinMode` lives in `runtime_settings.py`. |
| `runtime_settings.py` | Runtime settings service for DB-stored configuration (the settings that can change without redeploying, e.g. rate-limiter enabled flag), including the nh3-sanitized maintenance page HTML. |
| `about.py` | About-page data: runtime metadata, dependency versions, changelog, GitHub update checks. |
| `passkeys.py` | WebAuthn passkey registration and authentication service backing `app/routers/passkeys.py`. |
| `build_info.py` | Build/version metadata (git SHA, build date) surfaced via `/build-info`. |
| `__init__.py` | Package marker. |

## For AI Agents

### Working In This Directory
- Treat changes to `caddy_onboarding.py` and `ssllabs.py` as requiring focused regression coverage.
- Use repositories for persistence, including Caddy snapshots/state through `repositories/caddy_state.py`, and utilities for stateless helpers. Process execution belongs in the validated `supervisor.py` adapters rather than ad hoc subprocess calls elsewhere.
- `events.py`'s bus is in-process/in-memory — if the deployment model ever moves to multiple worker processes, SSE delivery would need rework; don't assume events fan out across processes today.

### Testing Requirements
- One `tests/test_<name>_service.py` (or similarly named) file per module — extend the matching file for any behavior change. `caddy_onboarding.py` in particular has two large, separate test files (`test_caddy_onboarding.py`, `test_caddy_onboarding_flow.py`).

### Common Patterns
- Async throughout; frequent use of `asyncio` primitives for coordinating with the external Caddy Admin API (`gillbates_caddy2_client`) and the SSL Labs API (`httpx2`); the GitHub release lookup goes through `gillbates-github-release-checker`.
- File-locking (`fcntl`) reused in a couple of services (e.g. `renewal.py`) mirroring the pattern in `app/database/session.py`.

## Dependencies

### Internal
- `app/repositories/*`, `app/utils/*`, `app/models/entities.py` (return types), `app/config/settings.py`.

### External
- `gillbates_caddy2_client` (Caddy Admin API), `gillbates_github_release_checker` (GitHub release lookup), `httpx2` (SSL Labs API calls), `asyncio`, standard library.

<!-- MANUAL: -->
