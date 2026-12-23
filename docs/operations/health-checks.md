# Health Checks

CaddyBuddy exposes unauthenticated liveness and readiness endpoints for container and service monitoring.

## Liveness

```bash
curl --fail http://127.0.0.1:8000/api/v1/health
```

The endpoint returns HTTP `200` when the web process can serve requests.

The image health check calls this endpoint as UID 1000. A healthy container does not mean Caddy onboarding or connectivity is complete; use readiness for that distinction.

## Readiness

```bash
curl --fail http://127.0.0.1:8000/api/v1/ready
```

Readiness returns HTTP `200` only when:

- runtime status can be evaluated;
- onboarding is complete;
- the configured Caddy Admin API is reachable.

It returns HTTP `503` while one of these conditions is not satisfied.

After a start, CaddyBuddy synchronizes with Caddy in the background. Until that finishes, changes that would affect Caddy are answered with HTTP `503` and the message `Caddy startup synchronization is still running. Please retry in a moment.`

## Build information

```bash
curl http://127.0.0.1:8000/api/v1/build-info
```

This endpoint reports the application version and build metadata and can be used to confirm a deployment upgrade.

For the full set of JSON endpoints, including authenticated ones, see the [API Reference](api-reference.md).
