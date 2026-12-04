# Milestone 08 — Phase 2 Full 8-Tool FastMCP Server (`core/mcp`)

## Goal
Upgrade `core/mcp` to expose all 8 tools backed by dual-SQLite auto-sync and enrich outlines and symbol reads with inline decision badges.

## Files
- `src/core/mcp/tools.py`
- `src/core/mcp/server.py`
- `tests/test_mcp_phase2.py`

## Todo
- [ ] Add the 5 Phase 2 tool functions to `src/core/mcp/tools.py` (calling `sync_workspace` automatically before graph/decision queries):
  - `search_symbols`
  - `query_code_graph`
  - `query_decisions`
  - `preview_decision_impact`
  - `curate_decisions`
- [ ] Enhance `get_file_outline` and `read_symbol` to attach concise 1-line governing decision badges (ID, title, `locked` status) when `.cbi/decisions.db` is present.
- [ ] Enforce default `limit` + `total_count` + `has_more` pagination on all search, graph, and decision queries.
- [ ] Register all 8 tools cleanly on `FastMCP` in `src/core/mcp/server.py`.
- [ ] Add `tests/test_mcp_phase2.py` testing all 8 MCP tools end-to-end, automatic sync after disk edits, and inline decision badges.

## Guardrails
- Keep all MCP wiring strictly inside `server.py` and `tools.py` — no extra wrapper classes or duplicate storage adapters.

## Verify
```bash
./venv/bin/pytest -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
