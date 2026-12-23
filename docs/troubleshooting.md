# Troubleshooting

## The container does not start

Check the logs:

```bash
docker compose -f docker/docker-compose.yaml logs caddybuddy
```

Verify that `SECRET_KEY` is set and sufficiently long, the `data` directory is writable, and `/etc/caddy/Caddyfile` is a file rather than a directory.

The container also stops when the mounted certificate storage cannot be made accessible (`Caddy certificate storage is not traversable`). Check that the filesystem supports POSIX ACLs and that the Compose file keeps the `DAC_READ_SEARCH` and `FOWNER` capabilities.

## Readiness returns 503

```bash
curl -i http://127.0.0.1:8000/api/v1/ready
```

Common causes:

- onboarding has not completed;
- the Caddy Admin API address is wrong;
- the API is not reachable from the container;
- Caddy is not running;
- the Admin API is bound only to a namespace that CaddyBuddy cannot access.

For a host Caddy instance from Docker, try `http://host.docker.internal:2019` and keep the `host-gateway` mapping from the example Compose file.

## Changes are refused right after a start

The message `Caddy startup synchronization is still running` disappears once CaddyBuddy has reached Caddy or the startup wait has ended. If the log then shows `Caddy startup reconcile timed out`, Caddy serves only the Caddyfile on disk until the next successful deployment. Check the Admin API address and that Caddy is running.

## Renewal or Admin API repair is unavailable

Forced renewal with a Caddy restart and the wizard's Admin API repair need a [runtime control mode](configuration/caddy-runtime.md#runtime-control-modes). It is set with an environment variable, not in **Settings**.

## Caddy does not start after a reboot

`systemctl status caddy` shows a failed start, and a manual `systemctl restart caddy` fixes it:

```text
Error: loading initial config: loading new config: starting caddy administration endpoint: listen tcp 10.30.0.1:2019: bind: cannot assign requested address
```

CaddyBuddy writes the host from the Caddy Admin API URL into the managed Caddyfile as `admin <host>:<port>`. If that host is a non-loopback IP on a bridge, VPN, or container network interface, systemd can start Caddy before the interface has its address. Caddy then cannot bind the Admin API and exits.

Find the interface that owns the address:

```bash
ip -br addr | grep 10.30.0.1
```

Add a drop-in with `systemctl edit caddy` and replace `cloudnet0` with that interface name:

```ini
[Unit]
Wants=sys-subsystem-net-devices-cloudnet0.device
After=sys-subsystem-net-devices-cloudnet0.device

[Service]
Restart=on-failure
RestartSec=5s
```

Then run `systemctl daemon-reload`. The device ordering waits for the interface, and `Restart=on-failure` covers the short gap until its address is assigned. If a known service creates the interface, such as `docker.service`, `wg-quick@wg0.service`, or `incus.service`, you can also add it to `After=`.

Do not bind the Admin API to `0.0.0.0` to work around this, because that can expose it on public interfaces.

## The Caddyfile mount is a directory

A volume entry in the short `source:target` form creates a missing source as a directory. The shipped Compose file uses the long form and fails to start instead. Stop the container and inspect the mistakenly created directory. Only remove it when empty:

```bash
docker compose -f docker/docker-compose.yaml down
sudo rmdir /etc/caddy/Caddyfile && sudo install -m 0644 /dev/null /etc/caddy/Caddyfile
docker compose -f docker/docker-compose.yaml up -d
```

If `rmdir` refuses, preserve and inspect the contents rather than deleting them recursively. Do not overwrite a real Caddyfile.

## Certificate data is missing

Confirm that Caddy's storage directory is mounted into CaddyBuddy and that the container user can read it. Custom Caddy storage locations require the matching `CADDY_CERTIFICATES_PATH`.

At start, the container grants the CaddyBuddy user (UID 1000) read access to the certificates. A force renewal deletes certificate artifacts and therefore also needs write access for that user, for example by running Caddy and CaddyBuddy under a shared UID or group. Without it, the force renewal fails with a permission error.

## SSL Labs scans fail

The domain must be a public hostname with a publicly reachable HTTPS service. Private addresses, local names, and URLs are rejected. Also verify the SSL Labs registration status under **Settings**.

## Login or form submissions fail behind HTTPS

Ensure the reverse proxy sends `X-Forwarded-Proto` and that `FORWARDED_ALLOW_IPS` trusts the proxy's actual source address. Do not trust arbitrary public clients.

## Email codes do not arrive or sign-in is locked

**Send test email** under **Settings → Email** names the failure: authentication failed, certificate check failed, could not connect, recipient refused, or outcome unknown. Check host, port, and connection security (port 587 usually needs STARTTLS, port 465 SSL/TLS). For certificate errors, correct the server hostname, certificate chain and CA trust; keep **Verify the server certificate** enabled. The account email must be a real address; the default is a placeholder.

If **Email PIN after password** is active and the mail server is down, accounts with the email PIN cannot finish signing in. Reset the mode with the database command in [Security](operations/security.md#email-pin-sign-in).
