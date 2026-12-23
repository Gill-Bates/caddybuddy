<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# static

## Purpose
Static assets served directly by the app: first-party CSS/JS/images plus vendored/bundled third-party JavaScript.

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `css/` | First-party stylesheets (`app.css`, `ui-lint-motion-reset.css`). |
| `js/` | First-party JavaScript (dashboard interactivity, forms, etc.). |
| `img/` | Images/icons/logos (e.g. `caddybuddy_1c.svg` used in README). |
| `vendor/` | Third-party/bundled JS, checked in rather than fetched from a CDN: `bootstrap/`, `chartjs/`, `codemirror/`, `confetti/`. |

## For AI Agents

### Working In This Directory
- `vendor/codemirror/` is a **build artifact**: it's produced by `tools/codemirror/` (`npm run build` there runs esbuild and writes `caddybuddy-codemirror.js` here). Do not hand-edit it — change the source in `tools/codemirror/` and in `js/caddy-editor.js` and `js/caddy-editor-braces.js` (not loaded directly: they import bare `@codemirror/*` specifiers and are bundled through `tools/codemirror/caddybuddy-codemirror.mjs`) and rebuild instead.
- `bootstrap/`, `chartjs/`, and `confetti/` under `vendor/` are checked-in third-party libraries; treat them as read-only unless deliberately upgrading a vendored version.
- `app-core.js` owns shared UI behavior, including password visibility and recovery-code copy/download/print. `app-forms.js` owns validation and saving; CodeMirror must reflect programmatic textarea changes after server formatting.
- The retention slider uses the ordered values rendered by `settings.html`. Unlimited is the rightmost option but remains `0` in the persistence contract.
- New-site disclosure and preset behavior lives in `app-forms.js`. Hiding the panel must preserve drafts; preset selection must not overwrite custom directives or bypass Validate → Save.

### Testing Requirements
- Use focused `../../tests/test_ui_*.py` checks for source-contract assertions and `../../tools/ui-lint/` for live browser, accessibility, and visual behavior.

## Dependencies

### Internal
- Referenced from `app/templates/*` via `url_path_for('static', ...)`.

### External
- `tools/codemirror/` (build source for the CodeMirror bundle).

<!-- MANUAL: -->
