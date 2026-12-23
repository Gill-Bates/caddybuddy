<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# docker

## Purpose
Container image definition and runtime bootstrap for deploying CaddyBuddy.

## Key Files
| File | Description |
|------|-------------|
| `Dockerfile` | Multi-stage build producing the published `giiibates/caddybuddy` image for linux/amd64 and linux/arm64. The runtime stage intentionally excludes `pip` and build tooling. |
| `Dockerfile.wheels` | Builds the private `gillbates-*` wheels from the commits in `../uv.lock` (needs the BuildKit secret `python_libraries_token`); its allowlist is `Dockerfile.wheels.dockerignore`. |
| `entrypoint.sh` | Container entrypoint. Runs as root to bootstrap `/app/data` and fix ownership/permissions, then drops privileges to the app user (UID/GID 1000) before starting the app. |
| `docker-compose.yaml` | Compose file for end users (referenced directly in the README Quick Start). |
| `README_DOCKER.md` | Docker-specific usage documentation. |

## For AI Agents

### Working In This Directory
- Check `../CHANGELOG.md` and recent commits before changing the image build or security posture.
- `entrypoint.sh` starts as root to repair data ownership and certificate ACLs, checks Caddyfile access without changing its permissions, then execs as UID/GID 1000 through `gosu`. Do not run the app as root.
- Certificate ACLs (`entrypoint.sh`): the default ACL sets `mask::rwx`, but a later `chmod` on a directory rewrites its ACL mask and can silently narrow the `rx` grant of the app user; check with `getfacl` when certificates become unreadable.
- Keep the final image free of build-only tooling. The `builder` installs the hashed `uv export` of `uv.lock` and the private wheels (named build context `wheels`, from `Dockerfile.wheels`) into a venv, runs `pip check`, removes `pip`, and the venv is copied into the runtime stage. uv, git, compilers and tokens never reach it. Follow `../AGENTS.md` when changing dependency resolution or the release build.
- The Compose capability list supports root bootstrap, not permanent application privilege. Keep `no-new-privileges`, loopback port binding and explicit mounts; the image health check probes `/api/v1/health` as UID 1000 and does not prove Caddy readiness.

### Testing Requirements
- See `../tests/test_dockerfile.py`, `../tests/test_docker_workflow.py`, `../tests/test_private_wheels.py`, and `../tests/test_entrypoint.py` — these assert on Dockerfile/entrypoint content and structure without requiring an actual Docker build.

## Dependencies

### Internal
- Packages `app/`, `run.py`, and build metadata; entrypoint provisions the `data/` volume consumed by `app/database/session.py`. The root `Caddyfile` is not copied into the image.

### External
- Debian-based Python base images and apt packages declared in `Dockerfile`; The Python base is pinned by digest and shared with `Dockerfile.wheels`; dependencies come from `../uv.lock`. A local build needs `./wheel-artifact` first (`../setup.conf`).

<!-- MANUAL: -->
