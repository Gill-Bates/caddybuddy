# Environment Variables

Most runtime integration settings are managed in the web UI after onboarding. Environment variables configure process-level behavior and advanced deployment options.

!!! note "Docker Compose"
    The example Compose file passes only `LOG_LEVEL`, `TZ`, `SECRET_KEY`, `FORWARDED_ALLOW_IPS`, and `CADDY_CERTIFICATES_PATH` into the container. It takes `SECRET_KEY` from your shell or `docker/.env`. Add any other variable under `environment:`. `CADDYBUDDY_VERSION` selects the image tag (default `latest`).

## Common variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | `change-me-in-production` (rejected) | Session-signing secret and fallback password pepper; must be at least 32 characters |
| `LOG_LEVEL` | `INFO` | `CRITICAL`, `ERROR`, `WARNING`, `INFO`, or `DEBUG` |
| `TZ` | `UTC` | IANA timezone such as `Europe/Berlin` |
| `HOST` | `0.0.0.0` | Listen address |
| `PORT` | `8000` | Listen port |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Comma-separated trusted proxy IP addresses or CIDR networks used for forwarded headers |
| `DATABASE_URL` | `sqlite:///data/caddybuddy.db` | SQLite database URL (`sqlite:///` followed by a path inside `data/`) |
| `CADDY_CERTIFICATES_PATH` | `/var/lib/caddy/.local/share/caddy/certificates` | Certificate directory exposed to CaddyBuddy |

Generate a session secret with:

```bash
head -c 32 /dev/urandom | base64
```

## Session settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `SESSION_HTTPS_ONLY` | `true` | Mark cookies `Secure` when the effective request scheme is HTTPS; local HTTP requests remain usable |
| `SESSION_SAMESITE` | `lax` | Session cookie SameSite policy |
| `PASSWORD_PEPPER` | unset | Optional additional password secret, at least 32 characters |
| `CB_PUBLIC_ORIGIN` | derived from the request | Externally reachable origin (`scheme://host[:port]`) that passkey ceremonies expect; must use HTTPS unless it targets localhost |
| `CB_PASSKEY_RP_ID` | derived from `CB_PUBLIC_ORIGIN` or the request | WebAuthn Relying Party ID (bare hostname); changing it invalidates registered passkeys |

Keep `SESSION_HTTPS_ONLY=true` and enforce HTTPS at the reverse proxy in production. This setting does not redirect or reject plain HTTP. `SESSION_SAMESITE=none` requires HTTPS-only mode and a real HTTPS connection for browser compatibility. Sessions expire after one hour of inactivity and at most 24 hours by default.

## Caddy runtime control

| Variable | Default | Purpose |
| --- | --- | --- |
| `CB_CADDY_CONTROL_MODE` | `disabled` | `disabled`, `systemd`, `docker`, or `script` |
| `CB_CADDY_SYSTEMD_UNIT` | `caddy` | systemd unit used for runtime control |
| `CB_CADDY_DOCKER_CONTAINER` | `caddy` | Docker container used for runtime control |
| `CB_CADDY_CONTROL_SCRIPT` | `/app/caddy-control.sh` | [Custom control script](caddy-runtime.md#control-script) |
| `CB_CADDY_CONTROL_TIMEOUT_SECONDS` | `30` | Runtime-control timeout |
| `CB_CADDY_RESTART_CONFIRMATION_REQUIRED` | `true` | Require confirmation before restarting Caddy |
| `CB_CERT_RENEWAL_MONITOR_TIMEOUT_SECONDS` | `180` | How long a certificate renewal is monitored |
| `CB_CERT_RENEWAL_POLL_INTERVAL_SECONDS` | `2` | Interval between renewal checks |

## Caddy connection and onboarding

| Variable | Default | Purpose |
| --- | --- | --- |
| `CADDY_ADMIN_TIMEOUT_SECONDS` | `10` | Admin API request timeout, at most 60 |
| `CADDY_STARTUP_RECONCILE_TIMEOUT_SECONDS` | `120` | How long CaddyBuddy waits for the Admin API at startup, at most 900 |
| `AUTO_ONBOARD` | `false` | Run onboarding at startup without the wizard |
| `CADDY_BASELINE` | built-in baseline | Caddyfile text used as the starting configuration |

!!! warning
    `AUTO_ONBOARD=true` lets CaddyBuddy take over the active Caddy configuration without the confirmation step.

## SSL Labs

| Variable | Default | Purpose |
| --- | --- | --- |
| `SSLLABS_API_BASE_URL` | `https://api.ssllabs.com/api/v4` | SSL Labs API endpoint |
| `SSLLABS_TIMEOUT_SECONDS` | `20` | Request timeout, at most 60 |
| `SSLLABS_CACHE_MAX_AGE_HOURS` | `24` | Maximum age of a cached SSL Labs assessment result that may be reused, 1 to 168 |

The registration email and history retention are configured in the web UI.

## Email

SMTP for the [email PIN](../operations/security.md#email-pin-sign-in) is configured in the web UI under **Settings → Email**; there is no environment variable for it.
