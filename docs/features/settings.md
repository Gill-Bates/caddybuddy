# Settings

Settings are grouped into four tabs. Changes in **Global Settings** are saved automatically.

| Tab | Contents |
| --- | --- |
| General | Global Settings and the Maintenance Page |
| Security | Password change and two-factor authentication |
| Passkey | Registered passkeys and enrollment |
| SSL Labs | Registered email address and rank-history retention |

## General

**Global Settings** holds:

- **Caddy Admin URL**: used for health checks, onboarding, and configuration deployment. See [Caddy Runtime](../configuration/caddy-runtime.md#admin-api).
- **Mounted Caddyfile Path**: the file CaddyBuddy manages.
- **Enable Rate Limiting**: protects sensitive endpoints against brute-force attempts.
- **Restart onboarding wizard**: resets the wizard and reopens step 1, after confirmation.

The **Maintenance Page** editor is described under [Sites](sites.md#stop-a-site-for-maintenance). On screens 1200 px and wider, both panels appear side by side.

## Security

Change the account password here. Two-factor authentication is enabled and disabled on this tab; both require the current password. Details are in [Security](../operations/security.md#two-factor-authentication).

## Passkey

Enroll, list, and remove passkeys, up to 10 per account. Details are in [Security](../operations/security.md#passkeys).

## SSL Labs

Register the email address for SSL Labs requests and set the rank-history retention. See [SSL Labs](ssl-labs.md).
