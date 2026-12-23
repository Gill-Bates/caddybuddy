<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# dependencies

## Purpose
FastAPI dependency-injection helpers (`Depends(...)`) shared across UI and JSON routes: session/auth resolution, CSRF tokens, CSP nonces, flash messages, template rendering and safe redirects.

## Key Files
| File | Description |
|------|-------------|
| `web.py` | All of the above. Key functions include `get_session_user` (resolve the logged-in `User` from the session cookie), `require_api_user`/`require_admin_api_user` (the shared `Depends(...)` auth gates for JSON API routes — 401 anonymous, 403 non-admin), `ensure_csrf_token`/`validate_csrf_token`, `ensure_csp_nonce`, `push_flash`/`pop_flashes`, `safe_redirect_path`/`redirect_to`, `initialize_user_session`, the pending second-factor state (`initialize_pending_otp_session`, `initialize_pending_pin_session`), and `render_template`. |
| `__init__.py` | Package marker (`"""Dependency helpers for web routes."""`). |

## For AI Agents

### Working In This Directory
- These helpers are consumed heavily by `app/routers/ui/*` and `app/routers/ui/_common.py`. Changes to session/CSRF behavior here affect every UI page.
- `_csrf_secret()` is `@cache`d — it derives from settings once per process; don't reintroduce per-request secret derivation.

### Testing Requirements
- Covered indirectly by the many `tests/test_ui_*.py` files and directly by `../../tests/test_security_middleware.py` for CSRF/session behavior.

### Common Patterns
- CSRF uses a domain-separated HMAC-SHA256 key. Session fingerprints bind the cookie to the account's password and enabled second-factor state; pending TOTP and email-PIN challenges are not authenticated sessions.

## Dependencies

### Internal
- Relies on `app/config/settings.py` (secrets, cookie config), `app/database/session.py` (session param), `app/models/entities.py` (`User`).

### External
- `fastapi` (`Request`, `Response`), standard library `hmac`/`hashlib`/`secrets`.

<!-- MANUAL: -->
