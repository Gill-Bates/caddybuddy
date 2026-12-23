# Security

## Deployment rules

- Put CaddyBuddy behind HTTPS.
- Keep the Caddy Admin API on loopback, a private network, or an internal Docker network.
- Bind the application port to loopback unless direct network access is intentional.
- Persist and protect the `data` directory because it contains the database and application state.
- Use a unique random `SECRET_KEY` of at least 32 characters.
- Restrict `FORWARDED_ALLOW_IPS` to trusted reverse proxies.
- Keep `SESSION_HTTPS_ONLY=true` in production.

## Application protections

CaddyBuddy includes:

- authenticated sessions that end after one hour of inactivity and at the latest after 24 hours;
- CSRF tokens and origin validation for state-changing browser requests;
- an invisible honeypot plus a signed, time-bound token on public authentication forms;
- security response headers;
- rate limiting for sensitive endpoints (IPv6 clients are limited per /64 network; a full client map uses a shared bounded overflow budget without evicting active limits; it can be switched off under **Settings → General**);
- password complexity validation;
- optional passkey (WebAuthn) sign-in as an alternative to a password;
- optional TOTP two-factor authentication with encrypted secrets, replay protection, and one-time recovery codes;
- optional email PIN as a second factor or as a sign-in without a password, with single-use codes that expire after ten minutes;
- constrained Caddy Admin API targets;
- validation before Caddy configuration deployment.

## Passkeys

Passkeys are enrolled per account under **Settings → Passkey**, up to 10 per account, each with an optional device name. Enrollment and deletion require the current password. A registered passkey can then be used to sign in from the login page instead of a password, using the device's built-in authenticator or a security key. The passkey button only appears on the login page once at least one passkey is registered.

- A passkey replaces the password only. The account's configured TOTP or email-PIN second factor still follows a successful passkey sign-in.
- Password sign-in always remains available. Removing a passkey — including the last one — cannot lock the account out.
- Registration is rate limited to 10 requests per minute. Sign-in is rate limited to 10 challenge requests per minute (60 per hour) and 5 verification attempts per minute (20 per hour). Failed verifications are logged with `reason=invalid_passkey`.

Each registration or sign-in must finish within five minutes of starting it.

Passkeys are bound to the hostname CaddyBuddy is served from. Changing the hostname invalidates every registered passkey, so set `CB_PASSKEY_RP_ID` explicitly if the hostname can change. `CB_PUBLIC_ORIGIN` sets the expected public address; see [Environment Variables](../configuration/environment.md#session-settings).

## Two-factor authentication

Two-factor authentication with an authenticator app is enabled per account under **Settings → Security**. An account uses either the authenticator app or an [email PIN](#email-pin-sign-in) as its second factor, never both. Enabling and disabling both require the current password. Setup shows a QR code, the Base32 secret, and the provisioning URI; the secret becomes active only after a valid code from the authenticator app confirms it. CaddyBuddy then shows eight single-use recovery codes exactly once.

- Codes are standard RFC 6238 TOTP values (SHA-1, six digits, 30-second period). Only the current time step is accepted, so the server clock must be synchronized (NTP).
- A code cannot be reused: each accepted time step is recorded per account.
- Each recovery code works once. On the one-time recovery page, use **Copy all codes**, **Download codes**, or **Print codes**, then store the result securely before selecting **I have saved these codes**.
- Codes issued before 1.6.3 remain usable in 1.6.3 but are scheduled for removal in 1.7.0. Disable and enable two-factor authentication to replace them before upgrading to 1.7.0.
- After a correct password, the second-factor prompt stays valid for three minutes and is rate limited to 5 attempts per minute and 20 per hour. Wrong codes are logged with `reason=invalid_otp`.
- Enabling, confirming, or disabling two-factor authentication and changing the password invalidate all other sessions of that account.

TOTP secrets are encrypted and recovery codes are hashed with keys derived from `PASSWORD_PEPPER` (falling back to `SECRET_KEY` when no pepper is configured). The same effective value also protects password hashes. Changing it makes existing password hashes, TOTP secrets, and recovery codes unusable; disabling two-factor authentication alone does not preserve password sign-in. Do not rotate it in place without a credential migration or password-reset plan for every affected account.

If both the authenticator and all recovery codes are lost, stop the container, back up the Compose example's `docker/data/caddybuddy.db`, and reset the factor directly in the database:

```bash
sqlite3 docker/data/caddybuddy.db "UPDATE users SET otp_enabled = 0, otp_secret = NULL, otp_recovery_codes = NULL, otp_last_verified_counter = NULL WHERE username = 'admin';"
```

Sign in with the password afterwards and enroll again.

## Email PIN sign-in

CaddyBuddy can send a six-digit code by email. The administrator picks one mode under **Settings → Email**:

| Mode | Behavior |
| --- | --- |
| Off | Default. Password sign-in, with an optional authenticator app per account. |
| Email PIN after password | Accounts that turned on **Email PIN** under **Settings → Security** get a code by email after the password or passkey. The factor stays optional: accounts without it sign in with the password only. |
| Email PIN sign-in | The login page offers **Sign in with an email code**. Enter the username or email address, then the code. Password sign-in stays available. |

- **Either or.** An account uses the authenticator app or the email PIN as second factor, not both. To switch, turn the other method off first (the current password is required). Turning on the email PIN is refused while the authenticator app is on, and the reverse. The server enforces this, not only the page.
- **Mode "Email PIN sign-in"** replaces only the password. If the account has an authenticator app, its code still follows.
- **Codes.** A code is valid for 10 minutes, works once, and a new code replaces the previous one. Five wrong entries make a code unusable. An account can request 5 codes per 15 minutes. Verification and resend are limited to 5 per minute and 20 per hour per client. Only a keyed digest of the code is stored.
- **No account lookup.** In the sign-in mode the answer is the same for known, unknown, deactivated, and address-less accounts, and no mail is sent for the last three.
- **Account email.** Codes go to the account email under **Settings → Security → Account email**. Changing the address turns the email PIN off until it is confirmed again with a new code.
- **Activation.** A mode other than Off can only be selected after a successful **Send test email** with the current delivery settings. Delivery settings are locked while a mode is active; switch to Off first. Leaving **Email PIN after password** turns the email PIN off on every account.
- **Monitoring.** Wrong codes are logged with `reason=invalid_mail_pin`, and rate-limit responses with `reason=rate_limited`. Codes never appear in logs.

Mail delivery always uses TLS (STARTTLS or implicit TLS). The SMTP password is encrypted with a key derived from `PASSWORD_PEPPER` (or `SECRET_KEY` without a pepper), is never shown again, and a blank password field keeps the stored one. Rotating the pepper makes it unreadable; enter it again.

!!! warning
    With **Email PIN after password**, an account that turned the email PIN on cannot sign in while the mail server is down: CaddyBuddy shows an error and does not skip the code. Keep another way to reach the database, or use a mode that keeps the password path.

If the mail server stays unreachable, stop the container, back up the Compose example's `docker/data/caddybuddy.db`, and turn the mode off:

```bash
sqlite3 docker/data/caddybuddy.db "UPDATE users SET mail_pin_enabled = 0 WHERE username = 'admin'; UPDATE app_settings SET value = 'off' WHERE \"key\" = 'mail_pin_mode';"
```

Restart the container and sign in with the password. Repair and test SMTP before enabling the mode again.

## Reverse-proxy headers

Caddy forwards the original client address, host, and scheme automatically:

```caddyfile
reverse_proxy 127.0.0.1:8000
```

Set `FORWARDED_ALLOW_IPS` to the exact IP addresses or CIDR networks of the proxies that connect to CaddyBuddy. Uvicorn then resolves `request.client` from `X-Forwarded-For`, walking a proxy chain from right to left. Incorrect trust can let clients spoof the address consumed by rate limiting and banning tools; never use `*` when untrusted clients can reach the application port directly.

## Failed-login monitoring

Rejected password, passkey, OTP, and email PIN login attempts emit one single-line event to the container log. Password, OTP, and email PIN login rate-limit responses emit the same event:

```text
2026-12-22 22:40:28 UTC | WARNING  | caddybuddy | SECURITY authentication_failed client_ip=198.51.100.27 username="admin" reason=invalid_credentials status_code=403
```

The event name, field order, reason values, and numeric status are stable for CrowdSec and Fail2Ban parsers. IPv4 and IPv6 addresses are normalized. User-controlled values are length-limited and JSON-escaped to prevent log injection. `client_ip=unknown` is emitted instead of trusting a malformed address.

Example Fail2Ban filter for `docker logs` or a Docker systemd-journal backend:

```ini
[Definition]
failregex = ^(?:\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \S+\s*)?\|\s*WARNING\s*\|\s*caddybuddy\s*\|\s*SECURITY authentication_failed client_ip=<HOST> username="(?:[^"\\]|\\.)*" reason=(?:anti_bot_rejected|invalid_credentials|invalid_otp|invalid_mail_pin|invalid_passkey|username_too_long|password_too_long|rate_limited) status_code=(?:400|401|403|429)$
ignoreregex =
```

The filter accepts the application line with or without its timestamp, since Fail2Ban may remove a recognized date before applying it. Test it with `fail2ban-regex` against your collected logs before enabling a jail; Docker JSON logs or journal prefixes need their own input configuration. Only configure it after `FORWARDED_ALLOW_IPS` identifies the complete trusted proxy chain, otherwise the logged address is the proxy rather than the originating client.

## Configuration ownership

CaddyBuddy is designed to own the active configuration after onboarding. Concurrent writers can bypass validation, overwrite generated content, or create a mismatch between the database and Caddyfile.

## Reporting vulnerabilities

Do not publish secrets or exploitable details in a public issue. Contact the repository owner through the channels listed on the [GitHub profile](https://github.com/Gill-Bates).
