# Milestone 06 — Dual-SQLite SQLAlchemy ORM, FTS5 & Graph Queries

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Persist the code index in SQLAlchemy 2.x ORM models backed by `.cbi/index.db` alongside a physically separate `.cbi/decisions.db`, with incremental dirty-file sync and fast FTS5 + graph queries.

## Files
- `src/core/storage/models.py`
- `src/core/storage/sync.py`
- `src/core/storage/queries.py`
- `tests/test_storage.py`

## Todo
- [ ] Define SQLAlchemy 2.x ORM models (`DeclarativeBase` + `Mapped[...]`) in `src/core/storage/models.py` across two isolated SQLite engines (WAL mode enabled):
  - `IndexBase` (`.cbi/index.db`): `FileRow`, `SymbolRow`, `EdgeRow` + SQLite FTS5 virtual table for symbols.
  - `DecisionBase` (`.cbi/decisions.db`): `DecisionRow`, `DecisionHistoryRow` + SQLite FTS5 virtual table for decisions.
- [ ] Implement `sync_workspace(workspace_root, ...)` in `src/core/storage/sync.py`:
  - Compare `.py` files' `(mtime_ns, sha256)` against `FileRow`.
  - Re-index only added, modified, or deleted files via `core.indexer` in a single transaction.
- [ ] Implement `src/core/storage/queries.py` returning Pydantic models (`ConfigDict(from_attributes=True)`):
  - `search_symbols(...)`: FTS5 + structured filters (`kind`, `module`, `inherits_from`, `returns_type`) + pagination (`limit`, `total_count`, `has_more`).
  - `query_code_graph(...)`: SQLite `WITH RECURSIVE` multi-hop neighborhood traversal across the 7 `EdgeKind`s with pagination.
- [ ] Add `tests/test_storage.py` covering incremental dirty-file sync, dual-DB rebuild safety (deleting `.cbi/index.db` preserves `.cbi/decisions.db`), FTS5 search, and multi-hop queries.
- [ ] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- Pure SQLAlchemy 2.x + SQLite FTS5 only — no vector-DB extensions.
- Do **not** add a `watchdog` background daemon in `core/storage/` (on-demand sync belongs here; file watching belongs in Milestone 10).

## Verify
```bash
./venv/bin/pytest tests/test_storage.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
