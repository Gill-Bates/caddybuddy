# Caddy Runtime

## Admin API

CaddyBuddy deploys configuration through Caddy's Admin API. The API must be reachable from the application but must not be exposed publicly.

The URL must include a port, without a path. Accepted hosts are:

- the names `localhost`, `host.docker.internal`, and `caddy`;
- loopback addresses;
- private addresses in `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, and `fc00::/7`.

Other host names, public addresses, and link-local addresses are refused.

Typical Docker-to-host configuration:

```text
http://host.docker.internal:2019
```

The example Compose file maps `host.docker.internal` through Docker's `host-gateway`.

## Caddyfile

The default container path is:

```text
/app/Caddyfile
```

The mounted path must point to a file named `Caddyfile`. It must be writable when CaddyBuddy imports, backs up, or replaces an existing host configuration.

## Certificate storage

Mount Caddy's storage directory when certificate inspection and renewal monitoring are required:

The shipped Compose file uses an explicit read-write bind mount with `create_host_path: false`. Set its source to the existing Caddy storage directory and keep `CADDY_CERTIFICATES_PATH` aligned with the certificate subdirectory visible inside CaddyBuddy.

The root entrypoint grants UID 1000 traversal and certificate-read ACLs before dropping privileges. It does not grant write access for artifact deletion; see [Certificate data is missing](../troubleshooting.md#certificate-data-is-missing).

## Runtime control modes

CaddyBuddy can operate without direct service control, or use:

- `systemd` for a host unit;
- `docker` for a named container;
- `script` for a deployment-specific control command.

Runtime control is separate from configuration loading through the Admin API. Keep it disabled unless restart or renewal workflows require it. The mode is set with `CB_CADDY_CONTROL_MODE`; see [Environment Variables](environment.md#caddy-runtime-control).

!!! note "Container deployments"
    The published image contains no `sudo`, `systemctl`, or Docker CLI, so the `systemd` and `docker` modes do not work in it as shipped.

### Control script

The script is called with `restart`, `reload`, or `status`. For `status`, print `running`, `active`, or `ok` when Caddy runs, or `stopped`, `inactive`, or `failed` when it does not, and exit with code 0.

The script must be inside `/app`, `/opt/caddybuddy`, `/usr/local/lib/caddybuddy`, or `/etc/caddybuddy`. The script and its parent directories up to that root must be owned by root and not writable by group or others.

## Trusted proxies

The baseline Caddyfile contains a disabled trusted-proxy example. Enable it only when Caddy runs behind a trusted proxy or CDN:

```caddyfile
servers {
    trusted_proxies static private_ranges
    trusted_proxies_strict
}
```
