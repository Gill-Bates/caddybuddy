## [1.6.3] - 2026-12-23

- `New` Email PIN: an optional six-digit code by email, either as second factor instead of the authenticator app or to sign in without a password. Set up SMTP and choose the mode under **Settings → Email**.
- `New` **Breaking:** `DATABASE_URL` must start with `sqlite:///` (change `sqlite+aiosqlite:///` if you set it yourself), and SQLite 3.46.1 or newer is required (included in the Docker image).
- `New` **Breaking:** `CB_SECRET_KEY` is now `SECRET_KEY` and `CB_CADDY_CERTIFICATES_PATH` is now `CADDY_CERTIFICATES_PATH`; rename them in your shell, `docker/.env`, and Compose file. Keep the secret value.
- `New` Log lines, including the access log, use a new single-line format; warnings and errors go to stderr.
- `Security` The Caddy Admin API address must be a loopback or private network address.
- `Security` Recovery codes issued before 1.6.3 stop working in 1.7.0. Before you upgrade to it, turn two-factor authentication off and on again under **Settings → Security**.


<details markdown="1">
<summary>Previous versions...</summary>

## [1.6.2] - 2026-12-18
- `New` Per-site maintenance mode: stop and start a site from the **All Sites** list. A stopped site keeps its domains and certificates in Caddy but answers every request with HTTP 503 and a maintenance page. The page is edited with a rich-text editor under Settings → General (sanitized to headings, paragraphs, lists, links, and basic text styles) and can be previewed before saving. On screens of 1200px and up, Global Settings and the Maintenance Page appear side by side.
- `New` The **All Sites** list can be filtered by state (running, stopped, disabled), and disabled action buttons explain why they are unavailable.
- `New` Two-factor setup and the recovery-code page have copy buttons for the secret, the provisioning URI, and all recovery codes. The sign-in page in setup mode shows the admin username it creates. The passkey remove button is icon-only with a tooltip and screen-reader label.
- `New` Accessibility: password checks announce met and not met to screen readers, the sidebar keeps keyboard focus inside while open, the SSL Labs history chart announces the selected period and offers text summaries, and focus outlines meet WCAG contrast, also in forced-colors mode.
- `New` CaddyBuddy requires Python 3.14 (the Docker image runs on it) and is now licensed under the Mozilla Public License 2.0 (previously MIT).
- `New` The Compose file is now `docker/docker-compose.yaml` (previously `docker-compose.yml.example`) and pulls `latest` by default. It runs with all capabilities dropped except those the entrypoint needs, `no-new-privileges`, and rotated logs. `docker compose` stops with a clear error when the Caddyfile or certificate path does not exist, and the entrypoint warns when `DAC_READ_SEARCH` is missing for a certificate directory it cannot read.
- `New` Rate limits use a built-in sliding window; IPv6 clients are limited per /64 network, and rejected requests carry a `Retry-After` header.
- `Fix` The SSL Labs scan button starts a fresh assessment instead of falling back to the cached result, and scans stuck for more than two hours are closed so they no longer block new ones.
- `Fix` SSL Labs reports an unregistered email address consistently, also when a scan or registration request is rejected, and a scan finishing late no longer lets a second scan for the same domain run alongside it.
- `Fix` Onboarding offers **Enable Admin API** only for loopback addresses, a Caddyfile above 512 KiB is rejected with a size message instead of a generic error, and the update check keeps a known update after a transient GitHub failure.
- `Fix` After **Validate**, the Caddyfile and site directives editors show the formatted text and saving keeps it. The Caddyfile formatter no longer misplaces lines after a nested block or after braces in comments and quoted strings.
- `Fix` A saved Caddyfile is flushed to disk together with its directory entry, so a power loss right after saving cannot bring back the previous file.
- `Fix` The sign-in page shown after too many attempts can be submitted after the wait without reloading, and keeps its passkey button.
- `Fix` The certificate button in the **All Sites** list asks "Request certificate for …?" for sites without a certificate, also after the list refreshes. A disabled site no longer triggers a certificate request.
- `Fix` Adding a passkey while the Passkey tab is open reloads the page to show it instead of leaving the dialog stuck on the busy label.
- `Fix` The Caddyfile and site directives editors no longer make iOS Safari zoom in on touch devices.
- `Security` Failed passkey sign-ins return the same message whether the passkey is unknown, belongs to an inactive account, or fails verification. A deactivated account cannot reach the second-factor step.
- `Security` Form bodies above 2 MiB are rejected with HTTP 413. The Caddy Admin API client no longer follows redirects, upstream URLs reject control characters, embedded credentials and invalid ports, and a damaged session cookie signs the user out instead of failing the request.
- `Security` Log tracebacks redact sensitive query parameters.
- `Security` Release images are built from hash-locked dependencies and a once-built set of private wheels, scanned with a complete Trivy report before they are pushed, and published per platform digest with an attestation. Pending Debian security updates are applied in every build stage.

## [1.6.1] - 2026-09-17

- `New` SSL Labs report and scan buttons are now icon-only, with descriptive tooltips and screen-reader labels.
- `New` The Sites and SSL Labs tables share compact 32px row controls on desktop; touch devices and narrow windows keep 44px targets.
- `New` The SSL Labs schedule's next run is shown as its own timestamp next to the schedule select instead of inside the dropdown.
- `Fix` Live updates no longer drop their server connection every 25 seconds, which lost events during the reconnect and could hit the `/events` rate limit with several tabs open.
- `Fix` The compact SSL Labs schedule select no longer makes iOS Safari zoom in when it is focused.
- `Fix` Toast notifications slide in and out again; previously they popped in and vanished without animation, and closing one removed it instantly.
- `Fix` Toasts now travel their exact distance to clear the viewport when sliding out, so stacked or bottom-anchored toasts no longer leave a visible sliver on screen.
- `Fix` The reduced-transparency accessibility preference now actually removes the sidebar backdrop blur; the override was previously nested in the wrong media query and never applied.
- `Fix` The dashboard's SSL Labs rank history card no longer flickers into view; its loading shell now fades into the chart or the empty state instead of popping in the instant the (usually near-instant) history fetch returns.
- `Fix` The Sites page's certificate days-remaining pill now shows just the count (e.g. "68d") with the full description available to screen readers, and the issue date, wildcard coverage, and remote-source notes render on one line with a separator instead of stacking without labels.
- `Fix` Fixed dark mode styling for admonitions and collapsible sections (e.g. this changelog's "Previous versions" block) on the documentation site.
- `Fix` Fixed the documentation site's light/dark logo toggle, which previously showed both logo variants stacked together.

## [1.6.0] - 2026-09-16

- `New` Added passkey (WebAuthn) sign-in as an alternative to a password: enroll and manage up to 10 passkeys per account in Settings, and sign in with them directly from the login page.
- `New` Added optional TOTP two-factor authentication for admin accounts: QR-code assisted setup in Settings, one-time recovery codes, and a dedicated sign-in step for the second factor.
- `New` Onboarding now warns when a host-mode Caddy Admin API binds to a non-loopback address that may be unavailable during boot, with guidance for reliable systemd startup.
- `New` The SSL Labs history retention factory default is now unlimited, and the dashboard's SSL Labs time-range selector now defaults to 90 days.
- `New` Release images are now built without a layer cache and install a freshly resolved dependency set, so every release ships current Python packages.
- `Fix` A Caddyfile mounted as a single file into the container (for example `/etc/caddy/Caddyfile:/app/Caddyfile`) is now written reliably. Startup sync no longer fails with "Permission denied" because the application directory itself is not writable.
- `Fix` The About page now renders the changelog inside the Docker image instead of reporting "Changelog not found".
- `Fix` The container health check now connects directly to the local health endpoint, so proxy environment variables can no longer influence it.
- `Fix` Toast notifications now appear at the bottom of the viewport instead of the top, with the newest toast at the bottom of the stack; auto-dismiss now pauses while a toast is hovered or focused.
- `Fix` The dashboard's SSL Labs rank history chart now only offers time ranges covered by the configured retention window, and hosts on a monthly scan schedule no longer show gaps in the earliest weeks of a range.
- `Security` Added invisible anti-bot checks to the sign-in and first-run account setup forms, combining a honeypot with a signed, time-bound form token; rejected submissions are logged in the same structured format used for other failed login attempts.
- `Security` The Docker image build no longer leaves `pip` installed in the base Python interpreter, closing a gap where pip's vendored dependencies (setuptools, msgpack) reappeared as reported vulnerabilities.

## [1.5.1] - 2026-09-14

- `New` Added CSRF protection to the onboarding wizard's form submissions.
- `Fix` Fixed Docker startup failing with "could not resolve CB_CADDY_CERTIFICATES_PATH" when no Caddy certificate storage was mounted.
- `Security` The Docker image now applies pending Debian security updates at build time and ships without pip, closing known vulnerabilities in base image packages.
- `Security` Added rate limiting to the Caddy status and settings endpoints.
- `Security` Login attempts with a malformed username no longer skip the dummy password check, keeping response timing consistent with normal failed logins.
- `Security` Restricted the internal systemd control helper to an explicit action allowlist.
- `Security` File ownership failures during atomic config writes are now logged instead of being silently suppressed.

## [1.5.0] - 2026-09-14

- `New` Added an About page with version information, release notes, and GitHub update checks.
- `New` Added monthly SSL Labs scans alongside weekly scheduling, with clearer endpoint grades and scheduling controls.
- `New` Added a best-effort certificate renewal request through the Caddy Admin API for installations without a runtime control mode. Caddy renews only certificates that are missing or within their renewal window.
- `New` Added an "Unlimited" option to the SSL Labs history retention slider, alongside finer-grained day steps (7, 14, 30, 90, 180, 365).
- `New` Relicensed under the MIT License (previously GNU AGPL-3.0).
- `Fix` Improved certificate renewal reliability, verification across all site domains, and error reporting for unavailable storage and failed Caddy operations.
- `Fix` Improved certificate status accuracy and refreshed results after renewal.
- `Fix` Improved responsive layouts for sites, SSL Labs, settings, and the Caddyfile editor.
- `Fix` The default Caddy logging configuration now writes to a rotating file instead of stdout only, preventing unbounded log growth.
- `Fix` Docker certificate-storage permission repair now fixes ownership per file instead of only the top directory, verifies a sample certificate is actually readable after repair, and reports clear errors when ACLs cannot be applied.
- `Security` Remote certificate checks now verify TLS trust and hostname coverage before reporting a certificate as valid.
- `Security` Hardened certificate cleanup and renewal planning to prevent affecting unrelated certificate and ACME account files.
- `Security` The Caddy Admin API client no longer honors proxy environment variables, closing a potential path for redirecting its internal requests.
- `Security` Docker certificate-storage ACL repair now grants read access only to `.crt` certificate files, excluding private keys and ACME account metadata; the storage path is also canonicalized before validation to prevent unsafe paths (e.g. containing `..`) from being accepted.
- `Security` Failed login attempts are now logged in a structured, parseable format (client IP, reason, status code) suitable for external banning tools such as fail2ban.
- `Security` The example Docker Compose file no longer trusts all proxy IPs by default; `FORWARDED_ALLOW_IPS` now defaults to `127.0.0.1` unless explicitly overridden.

## [1.4] - 2026-06-15

- `New` Added browser-based first-run setup so a fresh instance can create the initial admin account without container-only bootstrap steps.
- `New` Added a 4-step Caddy onboarding wizard: select runtime location, choose configuration source, verify Admin API and file access, then review and execute. Includes per-field status indicators, inline assisted Admin API enablement, and a confetti celebration on successful completion.
- `New` Added a richer Caddyfile editor with syntax highlighting, autocomplete, brace diagnostics, formatting help, and a safer deploy flow.
- `New` Added configurable Caddy control modes for renewals and restarts, covering systemd, Docker, and custom script execution.
- `New` Added an SSL Labs rank history chart to the dashboard with selectable time range (7 d – 1 y), per-domain focus view, and weekly grade samples.
- `New` Added monthly scheduling, retention controls, and inline actions to the SSL Labs page.
- `New` Improved certificate management with better wildcard detection, renewal guidance, artifact cleanup, and clearer site status labels.
- `Fix` Improved onboarding reliability when Caddy is missing, the Admin API is disabled, or the managed Caddyfile is not ready yet.
- `Fix` Improved Caddyfile deployment and rollback behavior, including restoring the previous config after failed admin loads.
- `Fix` Improved startup reconciliation so Caddy configuration, database state, and dashboard/status views stay in sync more reliably.
- `Fix` Improved UI consistency across dashboard, login, settings, onboarding, sites, and SSL Labs pages.
- `Security` Hardened Caddy Admin API target validation to allow only safe local/private addresses with explicit ports and no embedded credentials.
- `Security` Hardened session, CSRF, redirect, and security-header handling; CSP nonce now covers both inline styles and inline scripts.
- `Security` All JavaScript assets are served from local static files — no external CDN requests at runtime.
- `Security` Restricted control commands, script execution, and certificate cleanup to validated paths and permission checks.
- `Security` Reduced exposure of internal error details in UI responses and event streams.

## [1.3] - 2026-06-11

- `New` SSL Labs: Enabling a scan scheduler (weekly/monthly) automatically triggers a scan if no current result is available
- `New` SSL Labs: Report button is shown only while a scan result is still available in cache (80-hour window)
- `New` Caddy configuration is automatically reconciled with the database on startup
- `New` Caddyfile changes are written atomically (temp file + rename, no partial writes on crash)
- `New` Certificate renewal: improved error text and hint when Caddy manages the certificate internally
- `Fix` Configuration file path can now only point to allowed directories (/app, /etc/caddy, /config)
- `Fix` SSL Labs registration status now exposes the email address only in masked form
- `Fix` chmod hint for the sites directory now shows the correct group/ACL recommendation
- `Security` Minimum length for secret key (32 characters) and admin password (12 characters) is enforced
- `Security` Bcrypt cost and user roles are validated when creating users
- `Security` Forwarded-For wildcard (`*`) in proxy settings is rejected

## [1.2] - 2026-05-29

- ``New`` Certificate renewal button added to Sites actions for forcing certificate re-issuance
- ``New`` Real-time certificate renewal progress via SSE - shows "Renewing..." spinner during renewal
- ``New`` Validate button now auto-formats Caddyfile and site directives using Caddy's built-in formatter
- ``Fix`` Creating a new site now redirects back to /sites instead of the site detail page
- ``Fix`` SSL Labs "Report" button only shows when a scan completed successfully with a grade
- ``Fix`` Removed redundant "Primary domain" label from certificate status display
- ``Fix`` Footer now stays at the bottom of the page (sticky footer)
- ``Fix`` SSL Labs schedule dropdown alignment for unscanned domains in desktop view

## [1.1] - 2026-05-28
- ``New`` Adding a new Logo
- ``Fix`` Several Design improvements
- ``Fix`` Switch from Banner to Toast notification

## [1.0] - 2026-05-28

- ``New`` Initial Release

</details>
