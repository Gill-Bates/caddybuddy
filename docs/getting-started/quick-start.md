# Quick Start

The repository includes a Compose example for the published multi-architecture image.

## Prerequisites

- Linux on `amd64` or `arm64`
- Docker Engine with Docker Compose
- A running Caddy 2 installation, or a Caddy installation that will be connected later
- A private network path from CaddyBuddy to the Caddy Admin API

## Start CaddyBuddy

1. Clone the repository:

    ```bash
    git clone https://github.com/Gill-Bates/caddybuddy.git
    cd caddybuddy
    ```

2. Generate a strong session secret:

    ```bash
    export SECRET_KEY="$(head -c 32 /dev/urandom | base64)"
    ```

3. Ensure the paths used by the Compose example exist, because Compose refuses to start when a mounted host path is missing:

    ```bash
    mkdir -p docker/data
    sudo test -f /etc/caddy/Caddyfile
    sudo test -d /var/lib/caddy/.local/share/caddy
    ```

    If Caddy is not installed on this host yet, create the file only when it is absent:

    ```bash
    sudo test -e /etc/caddy/Caddyfile || sudo install -D -m 0644 /dev/null /etc/caddy/Caddyfile
    ```

    The onboarding wizard can start from the baseline. If certificate storage is elsewhere, change the source of its mount in `docker/docker-compose.yaml`. Without the storage mount, filesystem certificate inspection and artifact-based force renewal are unavailable.

4. Start the application:

    ```bash
    docker compose -f docker/docker-compose.yaml up -d
    ```

    Generate `SECRET_KEY` once and save it securely for future starts. Reuse it with the existing `docker/data` directory: by default it also protects passwords, second-factor material and stored SMTP credentials. See [Security](../operations/security.md#two-factor-authentication) before changing it.

5. Open `http://127.0.0.1:8000`.

## Complete the first run

An empty database opens the account setup screen. Create the `admin` account with a password that meets the [password rules](first-run.md#administrator-setup).

The onboarding wizard then:

1. identifies where Caddy runs;
2. chooses whether to import an existing configuration or start from the baseline;
3. verifies Admin API and file access;
4. shows the takeover summary before execution.

Continue with [First Run](first-run.md) for the onboarding details.

## Verify the service

```bash
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8000/api/v1/ready
```

`/health` confirms that the web process is running. `/ready` also requires completed onboarding and a reachable Caddy Admin API.
