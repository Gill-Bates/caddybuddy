<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-09-15 -->

# models

## Purpose
Dataclass row models for CaddyBuddy's SQLite database. The on-disk DDL lives in `app/database/schema.py`.

## Key Files
| File | Description |
|------|-------------|
| `base.py` | `Model` base (row decode/encode, validators on assignment), `TimestampMixin`, and the ISO 8601 UTC datetime helpers. |
| `entities.py` | All row models: `User`, `CaddyBuddyState`, `CaddyfileSnapshot`, `CaddyConfigVersion`, `CaddySyncEvent`, `Site`, `SslLabsTarget`, `SslLabsScan`, `SslLabsRankHistory`, `AppSetting`, `Passkey`, `PasskeyChallenge`. |
| `__init__.py` | Package marker (`"""ORM models for CaddyBuddy."""`). |

## For AI Agents

### Working In This Directory
- Repositories own ordinary aggregate queries. Existing transaction-bound services may query configuration snapshots/state directly; keep such exceptions narrow. Routers may import entity types for type hints but must not add raw ORM queries.
- This project does not use Alembic-style migrations visible here; schema changes must be made in `app/database/schema.py` and `entities.py` together and checked against `app/database/session.py` init logic and `tests/test_entities_hardening.py`/`test_models_base.py` for expected constraints.
- `Site` and `SslLabsTarget`/`SslLabsScan`/`SslLabsRankHistory` model the core domain (a managed Caddy site and its SSL Labs assessment history); `CaddySyncEvent`/`CaddyConfigVersion`/`CaddyfileSnapshot` track Caddy config sync/versioning; `CaddyBuddyState` and `AppSetting` hold singleton/key-value app state.

### Testing Requirements
- See `../../tests/test_models_base.py` and `test_entities_hardening.py`.

### Common Patterns
- `TimestampMixin` for `created_at`/`updated_at` columns; string-based enums/constraints enforced via validators rather than DB-level `CHECK` constraints in places.

## Dependencies

### Internal
- Consumed primarily by `app/repositories/*`, with entity types and tightly scoped transaction-bound operations also used by services and route helpers.

### External
- Python standard library only (`dataclasses`, `sqlite3`).

<!-- MANUAL: -->
