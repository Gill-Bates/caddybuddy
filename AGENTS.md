<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# caddybuddy

## Purpose
CaddyBuddy is a focused, server-rendered web control plane for administering a single [Caddy](https://caddyserver.com/) installation: guided first-run onboarding, site and Caddyfile management, certificate visibility/renewal, scheduled SSL Labs assessments, and health monitoring. It is a Python 3.14 FastAPI application (stdlib `sqlite3` + `gillbates-sqlite-toolkit`, Jinja2 templates) shipped as a single Docker image.

## Key Files
| File | Description |
|------|-------------|
| `run.py` | Process entrypoint: builds uvicorn config/logging, prints startup banner, runs the ASGI app. |
| `pyproject.toml` | Single source of truth for project version and dependencies (build-system, `[project]`, `docs` extra, ruff config). Only the `app` package is distributed. |
| `Caddyfile` | Host/development starter configuration read by onboarding when available; it is not copied into the Docker image. |
| `setup.conf` | Maintainer command notes, not application configuration. Do not source it or treat embedded examples as credentials. |
| `zensical.toml` | Config for the Zensical documentation site built from `docs/`. |
| `CHANGELOG.md` | Human-curated release history. |
| `README.md` | Project overview, screenshots, quick start. |
| `LICENSE` | Mozilla Public License 2.0 text. |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `app/` | The FastAPI application package — the only Python package actually shipped (see `pyproject.toml`). See `app/AGENTS.md`. |
| `docker/` | Container image (Dockerfile), entrypoint script, and Compose example. See `docker/AGENTS.md`. |
| `docs/` | Zensical documentation source, published via GitHub Pages. See `docs/AGENTS.md`. |
| `tests/` | Pytest suite (plus a few standalone `.mjs` frontend-logic tests) mirroring `app/` module names. See `tests/AGENTS.md`. |
| `tools/` | Developer tooling: CodeMirror asset bundler and the Playwright-based UI lint/visual-regression harness. See `tools/AGENTS.md`. |

Not documented here (generated, runtime, or tool-local state, all gitignored): `site/` (Zensical build output), `data/` (runtime SQLite DB + lock files), `.venv*`, `node_modules/`, `.omc/`, `.omx/`, `.claude/`, `.codex/`, `__pycache__/`.

## For AI Agents

### Working In This Directory
- This is a single-package project: only `app/` ships (see the `[tool.setuptools.packages.find]` comment in `pyproject.toml`). Everything else is dev/docs/CI tooling.
- Python 3.14 with async-first I/O (FastAPI + stdlib `sqlite3` through `gillbates-sqlite-toolkit`, run on worker threads via `DbSession`). Keep I/O-bound paths async; pure helpers may remain synchronous.
- Templates are server-rendered Jinja2 (`app/templates/`) — this is not an SPA; there is no frontend build step for the main UI beyond the vendored/bundled JS in `app/static/vendor/`.
- Linux only (amd64, arm64), CPython 3.14, SQLite >= 3.46.1 (the library of the digest-pinned `python:3.14-slim` image); code does not use newer SQL features without a runtime check and keeps no path for older SQLite.
- The app uses one SQLite database with WAL/transaction coordination; an `fcntl` sidecar lock serializes cross-process initialization only. See `app/database/AGENTS.md` before touching session/engine code.

### Testing Requirements
- Use the repository-local environment for Python commands.
- Python: `uv run --no-sync python -m pytest` from the repo root; tests in `tests/` generally follow the source module or behavior they cover. `python -m pytest` keeps the repository on the import path.
- Lint: `uv run --no-sync ruff check --output-format=github .`. Check formatting on changed Python files and report pre-existing format failures separately.
- Frontend/UI: `tools/ui-lint/` runs Playwright-based accessibility, visual-regression, and lint checks against the running app; narrow `.mjs` logic tests run with `node --test tests/*.mjs` from the repo root.

### Common Patterns
- Preferred layering: `routers/` orchestrate HTTP concerns, `services/` own non-trivial business workflows, `repositories/` own ordinary aggregate access, and `models/` define persistence. Existing routers may call repositories for simple lookups, and services reach the database only through repositories; follow the local guide before adding a new exception. `schemas/` holds shared Pydantic API contracts.
- Copyright header convention: most `.py`/`.sh` files open with a `#!/usr/bin/env ...` + `Copyright (C) 2026 Gill-Bates` banner comment — match it in new files.

## Dependencies

### Internal
- `app/` is self-contained; `docker/` packages it; `docs/` and `tools/` are independent of `app/` at runtime (though `tools/codemirror/` builds an asset consumed by `app/static/vendor/codemirror/`).

### External
- Runtime declarations live in `pyproject.toml` and resolve through `uv.lock`: FastAPI/Uvicorn, the compiled `gillbates-*` packages, Pydantic, Jinja2, bcrypt, cryptography, httpx2, nh3, Markdown, QR generation and WebAuthn. `gillbates-watchdog` is declared but is not currently imported by `app/`; do not infer active supervision from that declaration.
- Docs: `zensical==0.1.7` (`docs` optional-dependency extra).

<!-- MANUAL: Any manually added notes below this line are preserved on regeneration -->

## Coordination and documentation

- Check local `.agents/COORDINATOR.md` claims and the working tree before edits. Preserve another session's uncommitted work; commit only when explicitly requested.
- User documentation lives in `docs/`, with root configuration `zensical.toml`. Keep instructions here and in the child `AGENTS.md` files; keep task reports and verification gaps in local `.agents/` files.
- Document existing behavior, not work that another agent has only started. Browser fixture checks, a real application startup and a live Caddy/container check are different evidence.

## Build and release artifacts

Use the `ci-pipelines` release and Trivy gate rules for pipeline changes. Build each release
image once per target platform. Smoke-test and scan that image in the local Docker store, verify
its image ID before pushing, and build the multi-arch index from the platform digests returned by
the pushes. Attach attestations to the published digest. Use the scanner supplied by a reviewed,
SHA-pinned Trivy action, or a release CLI verified by checksum or signature. Retain the full
vulnerability report before filtering the blocking verdict.


- Runner labels are concrete OS-version labels, never `-latest`: `ubuntu-26.04` for amd64 and `ubuntu-26.04-arm` for arm64, so both architectures run the same Ubuntu version. Use the newest stable label confirmed in GitHub's runner table and re-check it with each pipeline change. Changing the version means changing the workflows, the tests or scripts that mirror the label and this bullet together. No actionlint config or job exists here; add labels to one only with the maintainer's agreement.

**Current implementation**

`ci.yml` job `wheels` builds the `gillbates-*` wheels once per architecture from the commits in
`uv.lock` (`docker/Dockerfile.wheels`, BuildKit secret `python_libraries_token` from
`RELEASE_TOKEN`, shared checker pinned once by `SHARED_CHECKER_COMMIT`), seals them and uploads
`wheels-<arch>`. Consumers run `tools/private_wheels.py verify` first. The `check` legs install
`wheels-amd64`; `uv lock --check` guards the lock. Tests and the image install the public
dependencies from `uv export --frozen` (`--require-hashes --only-binary :all: --no-deps`), then
the wheels as files, then `pip check`. uv is pinned (0.14.0) and never reaches the runtime
stage. Builder and runtime share one digest-pinned Python base (`ARG PYTHON_IMAGE`, kept equal
by `tests/test_private_wheels.py`). `docker-build.yml` builds one image per architecture with
only `wheels/` as named context, records the image ID, and runs the smoke test, `tree` and
`imports` checks and Trivy on that ID. Trivy is the default scanner of the SHA-pinned action
with `TRIVY_IGNOREFILE: /dev/null` and no filter; `tools/trivy_report.py` derives the verdict
(fixable CRITICAL/HIGH block, `.trivyignore` entries need an expiry). `release_publish.py push`
re-checks that the tag still names the scanned ID and takes the single digest from the push
output; the index is built from those digests, and `attest` attests the index digest.

Open gaps: `ci.yml` has no source Trivy scan, actionlint or zizmor job; no job uses a protected
`environment`; the first CI run with `RELEASE_TOKEN` and the registry secrets has not been
observed.
