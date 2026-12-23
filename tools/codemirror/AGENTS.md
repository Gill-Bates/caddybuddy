<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# codemirror

## Purpose
Builds the CodeMirror 6 editor used by both Sites and Caddyfile into a single browser bundle.

## Key Files
| File | Description |
|------|-------------|
| `caddybuddy-codemirror.mjs` | Esbuild entry point that re-exports `initialize` from `app/static/js/caddy-editor.js`; that module imports CodeMirror packages and the first-party brace scanner into the browser bundle. |
| `package.json` | Defines the `build` script: `esbuild` bundles `caddybuddy-codemirror.mjs` into `../../app/static/vendor/codemirror/caddybuddy-codemirror.js` (IIFE format, global name `CaddyBuddyCodeMirror`, minified). |

## For AI Agents

### Working In This Directory
- The build **output** lives in `app/static/vendor/codemirror/` — that file is generated, not hand-edited. After changing editor sources, run `npm run build` from this directory and keep the regenerated bundle with the change. Commit only when requested.
- This package is pinned (exact versions in `package.json`, unlike `ui-lint/` which uses `"latest"`) — bump versions deliberately, not incidentally.

### Testing Requirements
- Run `npm run build`, then `uv run --no-sync python -m pytest tests/test_ui_caddyfile.py tests/test_ui_sites.py` from the repository root. The brace scanner is covered by `node --test tests/test_caddy_editor_braces.mjs`. Verify Validate → Save synchronization in a browser when changing editor events.

## Dependencies

### Internal
- Output consumed by `app/templates/caddyfile.html` via `app/static/vendor/codemirror/caddybuddy-codemirror.js`.

### External
- `@codemirror/*` packages (pinned versions), `codemirror` meta-package, `esbuild`.

<!-- MANUAL: -->
