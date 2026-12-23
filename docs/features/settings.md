# Settings

Settings are grouped into five tabs. Changes in **Global Settings** are saved automatically.

| Tab | Contents |
| --- | --- |
| General | Global Settings and the Maintenance Page |
| Security | Password change, two-factor authentication, email PIN, and account email |
| Passkey | Registered passkeys and enrollment |
| Email | SMTP delivery settings and the email PIN mode |
| SSL Labs | Registered email address and rank-history retention |

## General

**Global Settings** holds:

- **Caddy Admin URL**: used for health checks, onboarding, and configuration deployment. See [Caddy Runtime](../configuration/caddy-runtime.md#admin-api).
- **Mounted Caddyfile Path**: the file CaddyBuddy manages.
- **Enable Rate Limiting**: protects sensitive endpoints against brute-force attempts.
- **Restart onboarding wizard**: resets the wizard and reopens step 1, after confirmation.

The **Maintenance Page** editor is described under [Sites](sites.md#stop-a-site-for-maintenance). On screens 1200 px and wider, both panels appear side by side.

## Security

Change the account password here. **Show password** and **Hide password** change only the field's display, not its value or submission. Two-factor authentication is enabled and disabled on this tab; both require the current password. Details are in [Security](../operations/security.md#two-factor-authentication).

The **Email PIN** card turns the email code on or off for the account as second factor; it needs the mode **Email PIN after password** and an account email, and it is locked while the authenticator app is on. The **Account email** card sets the address that receives codes. Both require the current password. See [Email PIN sign-in](../operations/security.md#email-pin-sign-in).

## Passkey

Enroll, list, and remove passkeys, up to 10 per account. Details are in [Security](../operations/security.md#passkeys).

## Email

**Email delivery** holds the SMTP host, port, connection security (STARTTLS or SSL/TLS), certificate verification, optional username and password, sender address, and sender name. **Send test email** delivers a message to the account email. The settings are stored in the database, not in environment variables. The password is never displayed; leave the field empty to keep the stored one.

**Email PIN** selects Off, Email PIN after password, or Email PIN sign-in. A mode other than Off needs a successful test email, and delivery settings are locked while it is active. Details are in [Security](../operations/security.md#email-pin-sign-in).

## SSL Labs

Register the email address for SSL Labs requests and set the rank-history retention. The slider increases from 7 days to 1 year, with **Unlimited** at the right end. Unlimited remains the factory default. Changes save automatically; a failed save restores the previous position and shows an error. See [SSL Labs](ssl-labs.md).
