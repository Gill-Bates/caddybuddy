<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# docs

## Purpose
Source content for the user manual (Zensical site), published to GitHub Pages (`https://gill-bates.github.io/caddybuddy/`). Built via `zensical.toml` at the repo root into `../site/` (generated, gitignored — never edit `site/` by hand).

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `getting-started/` | Installation, quick start, and first-run Markdown guides. |
| `configuration/` | Caddy runtime and environment configuration reference. |
| `features/` | Per-feature documentation for dashboard, sites, Caddyfile, SSL Labs, Settings, and About. |
| `operations/` | Health-check, security, and API reference documentation. |
| `assets/` | Images and static assets embedded in docs pages. |
| `stylesheets/` | Custom CSS overrides for the Zensical classic theme (`extra.css`, referenced in `zensical.toml`). |

## For AI Agents

### Audience
- The docs are an end-user manual for operating CaddyBuddy. Do not add development, architecture, or contributor content; that belongs in the repository's `AGENTS.md` files.

### Working In This Directory
- This is documentation content (Markdown), not application code — changes here don't require `pytest`, but should stay consistent with actual `app/` behavior (this repo has `tests/test_docs_workflow.py` asserting on docs build/workflow expectations).
- `docs/changelog.md` and `docs/license.md` are copied from `../CHANGELOG.md` and `../LICENSE` by `.github/workflows/docs-build.yml` and are gitignored. Edit the root sources, never these generated copies.
- Navigation structure and active plugin config (search, minify, git revision dates) live in `../zensical.toml`, not here — update both together when adding or moving pages.
- Keep UI labels, defaults, request paths and recovery steps aligned with their implementation. Pending tasks and test results belong in local reports, not end-user pages. `AGENTS.md` is excluded from the published site.

### Testing Requirements
- `tests/test_docs_workflow.py` covers build assumptions. Copy the generated changelog/license inputs before running `zensical build --config-file zensical.toml --strict --clean` with the pinned docs extra. When the application environment is shared, `uv tool run --from zensical==0.1.7 zensical` keeps docs tooling separate.
- Build disposable verification output in a temporary copy outside the repository. Check navigation targets and internal anchors; a rendered site alone does not prove the prose matches the application.

## Dependencies

### External
- `zensical` (pinned in the `docs` optional-dependency group of `../pyproject.toml`).

<!-- MANUAL: -->
