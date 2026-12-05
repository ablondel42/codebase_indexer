# Milestone 05 — Phase 1 Stateless FastMCP Server (`core/mcp`)

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Expose the 3 Phase 1 read/LSP capabilities directly through `core/mcp/{tools.py, server.py}` with lazy `ty` startup and zero wrapper bloat.

## Files
- `src/core/mcp/tools.py`
- `src/core/mcp/server.py`
- `src/core/mcp/__init__.py`
- `tests/test_mcp_phase1.py`

## Todo
- [ ] Implement the 3 plain tool functions in `src/core/mcp/tools.py`:
  - `get_file_outline(path, include_private=True, include_docstrings="first_line")` -> calls `core.ast` directly.
  - `read_symbol(targets, include_context=True, collapse_class_methods=True)` -> slices workspace symbols via `core.ast` directly (**never starts `ty`**); resolves external stdlib/venv targets via `importlib.util.find_spec` (with lazy `ty` fallback) + `core.ast.read_external_contract`.
  - `inspect_lsp(action, file_path, symbol_or_expr=None, line=None, column=None, new_name=None, unsaved_content=None)` -> uses `core.source` token snapping + lazy `TyLspClient(diagnostic_mode="openFilesOnly")` for `type_info`, `references`, `call_hierarchy`, `diagnostics`, `rename_preview`.
- [ ] Register the 3 tools in `src/core/mcp/server.py` using top-level `from fastmcp import FastMCP` and expose `main()` for `cbi-mcp`.
- [ ] Keep `src/core/mcp/__init__.py` docstring-only so `python -m core.mcp.server` runs without a `runpy` warning.
- [ ] Add `tests/test_mcp_phase1.py` testing all 3 tools end-to-end and asserting workspace-only `read_symbol` leaves the `ty` client unstarted.
- [ ] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- Keep Phase 1 MCP strictly in `server.py` and `tools.py` — no extra service classes or controller wrappers.
- Zero `try / except ImportError` compatibility shims.

## Verify
```bash
./venv/bin/pytest -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
