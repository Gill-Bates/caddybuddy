# First Run

## Administrator setup

On the first start with an empty database, CaddyBuddy asks you to create the administrator password in the browser. The username is `admin`.

The password must include:

- at least eight characters;
- an uppercase letter;
- a lowercase letter;
- a digit;
- a special character.

Password managers and pasting are supported.

## Onboarding modes

The wizard has four steps: **Caddy runtime**, **Configuration**, **Access check**, and **Summary**.

In the first step, choose where Caddy runs:

- **Caddy runs on this host**: you then choose to import the existing active configuration or to start from an empty Caddy;
- **Caddy runs in a Docker container**;
- **Caddy is not installed yet**: CaddyBuddy stores the settings and finishes once Caddy is reachable.

The access check needs the Caddy Admin API URL, an ACME/TLS email address, and the Caddyfile path. Run it again after changing any of them. Available actions depend on whether CaddyBuddy can reach the Admin API and read or write the configured Caddyfile.

### Existing configuration

When importing an existing Caddyfile, CaddyBuddy checks the file, creates a backup during takeover, and switches management to its generated configuration.

### Fresh baseline

The default baseline includes:

- global JSON runtime logging with rotation;
- reusable standard and strict security-header snippets;
- the global ACME email once configured.

### Admin API repair

For host deployments with a loopback Admin API URL, the wizard can add the Admin API directive to the Caddyfile and restart Caddy after you confirm. It creates a backup first. The option appears only when the Caddyfile is writable and a [runtime control mode](../configuration/caddy-runtime.md#runtime-control-modes) is configured.

!!! danger "Configuration ownership"
    The final wizard step confirms that CaddyBuddy becomes the exclusive manager of the active Caddy configuration. Keep other automation from writing to the same Caddyfile.

## After onboarding

Use **Settings** to configure the Caddy Admin URL, mounted Caddyfile path, rate limiting, SSL Labs registration and rank-history retention. Configure optional [passkeys, TOTP or email codes](../operations/security.md) after the administrator account is working.

To run the wizard again, use **Restart onboarding wizard** under **Settings → General**.

Then create the first site under **Sites** or review the generated configuration under **Caddyfile**.
