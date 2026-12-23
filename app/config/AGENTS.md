<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# config

## Purpose
Application configuration: environment-driven settings, the shared rate limiter instance, and uvicorn/application logging setup.

## Key Files
| File | Description |
|------|-------------|
| `settings.py` | Main `pydantic-settings` model — env var parsing, validation (paths, timezone, URLs), and the cached `get_settings()` accessor. |
| `limiter.py` | Per-route sliding-window limiter keyed by the Uvicorn-resolved client address. The shared enabled flag is updated at runtime from DB-stored settings (see `app/services/runtime_settings.py`). |
| `logging.py` | Binds `gillbates-logging` (`LineLog`) as the application log format, adds URL secret redaction and wires the uvicorn loggers; `run.py` starts uvicorn with `log_config=None`. |
| `__init__.py` | Package marker. |

## For AI Agents

### Working In This Directory
- `get_settings()` is `@cache`d — settings are read once per process. Don't call the underlying constructor directly elsewhere; import and use `get_settings()`.
- The `limiter` object owns the shared enabled flag; each `rate_limit(...)` dependency owns a `SlidingWindow`. IPv6 clients share a /64; IPv4-mapped addresses retain their IPv4 identity.
- A full client map uses a bounded shared overflow window, not eviction of active clients. Preserve its budget when ordinary slots become free; cleanup is scheduled from expiry times.

### Testing Requirements
- See `../../tests/test_settings.py`, `test_logging_config.py`, `test_runtime_settings.py` and `test_rate_limit.py`.

### Common Patterns
- Settings use `pydantic.Field`/`AliasChoices` for env var aliasing and `field_validator`/`model_validator` for cross-field validation (e.g. URL normalization via `urlsplit`/`urlunsplit`).

## Dependencies

### Internal
- Consumed by nearly every other `app/` subpackage (routers, services, database, middleware) for configuration values.

### External
- `pydantic`, `pydantic-settings`, `uvicorn`, `gillbates-logging`.

<!-- MANUAL: -->
