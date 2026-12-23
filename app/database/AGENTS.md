<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-09-15 | Updated: 2026-12-22 -->

# database

## Purpose
`sqlite3` session management for the SQLite-backed application database, built on `gillbates-sqlite-toolkit`, including the file-locking bootstrap needed because the app runs against a single shared SQLite file.

## Key Files
| File | Description |
|------|-------------|
| `session.py` | `DbSession` and `SessionFactory` (one toolkit connection per request, blocking calls on worker threads), schema bootstrap/validation, known repairs, and `fcntl`-based serialization of database initialization across processes. |
| `schema.py` | The on-disk DDL per table; it must keep matching what deployed databases contain. |
| `queries.py` | Row helpers (`fetch_one`, `insert_row`, `update_row`, ...) used by repositories. |
| `__init__.py` | Package marker. |

## For AI Agents

### Working In This Directory
- The `fcntl` sidecar lock in `session.py` serializes schema/database initialization across processes; ordinary requests rely on SQLite WAL, transactions, and connection pragmas rather than that lock. Do not broaden or weaken either mechanism without dedicated concurrency tests.
- Every blocking `sqlite3` call goes through `DbSession.read` or `DbSession.write` (`asyncio.to_thread`). The first write opens `BEGIN IMMEDIATE`; the caller commits or rolls back. Values are always bound parameters; identifiers come from model classes only.
- Sessions should be obtained through the dependency-injection path (`app.dependencies.web` / FastAPI `Depends`), not instantiated ad hoc in routers.
- Initialization applies explicit known table/column repairs in `session.py`, then checks required columns and uniqueness and creates missing indexes. Unsupported schemas are rejected; do not add an implicit general-purpose upgrade path.
- Keep DDL, model validation and supported repair paths aligned. Repairs and validation run in one `BEGIN IMMEDIATE` transaction and roll back on failure.

### Testing Requirements
- See `../../tests/test_database_session.py`; extend it for locking, repair, or session-lifecycle behavior changes. Repository and service tests use real files through `tests/db_support.py`.

## Dependencies

### Internal
- Used by `app/dependencies/web.py` and, transitively, every router/service that touches the database.

### External
- `gillbates-sqlite-toolkit` (connect, WAL/pragma checks), standard-library `sqlite3`.

<!-- MANUAL: -->
