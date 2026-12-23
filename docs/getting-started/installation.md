# Installation

## Docker Compose

Docker is the recommended production path. The example file at `docker/docker-compose.yaml` publishes CaddyBuddy only on the host loopback interface:

```yaml
ports:
  - "127.0.0.1:8000:8000"
```

It mounts:

| Host path | Container path | Purpose |
| --- | --- | --- |
| `/etc/caddy/Caddyfile` | `/app/Caddyfile` | Managed Caddyfile |
| `./docker/data` | `/app/data` | SQLite database and runtime state |
| `/var/lib/caddy/.local/share/caddy` | same path | Certificate inspection, renewal monitoring and force renewal (read-write) |

Pull and start the image:

```bash
export SECRET_KEY="$(head -c 32 /dev/urandom | base64)"
docker compose -f docker/docker-compose.yaml pull
docker compose -f docker/docker-compose.yaml up -d
```

!!! warning "Create the mounted host paths first"
    Compose does not create the Caddyfile or the certificate storage. When one of them is missing, `docker compose up` stops with `bind source path does not exist`. Create the paths, or change the mount sources, as described in [Quick Start](quick-start.md).

## Reverse proxy

Expose CaddyBuddy through HTTPS:

```caddyfile
caddybuddy.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Set `FORWARDED_ALLOW_IPS` to the address or CIDR network of every reverse proxy that connects directly to CaddyBuddy. Caddy supplies `X-Forwarded-For` automatically. The Compose example keeps the safe loopback default; override it with the proxy container address or Docker network, for example `172.20.0.0/16`. Never use `*` on a port reachable by untrusted clients.

## Upgrade

For image-based deployments:

```bash
docker compose -f docker/docker-compose.yaml pull
docker compose -f docker/docker-compose.yaml up -d --force-recreate
```

Persist and back up the Compose example's `docker/data` directory before upgrading.

### Upgrading to 1.6.3

- `CB_SECRET_KEY` is now `SECRET_KEY` and `CB_CADDY_CERTIFICATES_PATH` is now `CADDY_CERTIFICATES_PATH`; the old names are ignored. Rename them in your shell, `docker/.env`, and your own Compose file, or take over the current `docker/docker-compose.yaml`. Keep the secret value unchanged.
- Log lines use a new single-line format, `<time> | <level> | caddybuddy | <message>`. Adjust your own Fail2Ban or CrowdSec filters; see [Failed-login monitoring](../operations/security.md#failed-login-monitoring).
- The Caddy Admin API address must be `localhost`, `host.docker.internal`, `caddy`, a loopback address, or a private address (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`). Other addresses are refused.
- If you set `DATABASE_URL` yourself, it must start with `sqlite:///`. The former `sqlite+aiosqlite:///` form is rejected at startup. Existing database files stay usable.
- Existing two-factor recovery codes still work once each in 1.6.3. Codes issued before 1.6.3 are scheduled to stop working in 1.7.0. Replace them beforehand by disabling and enabling two-factor authentication, then securely saving the new codes.
