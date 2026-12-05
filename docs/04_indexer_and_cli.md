# Milestone 04 — Two-Pass Indexer, Architecture Boundary Tests & CLI

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Compose Pass 1 (`core.ast`) and Pass 2 (`core.lsp`) cleanly in a thin orchestrator without protocol/adapter bloat, verify module isolation in tests, and wire a minimal `cbi` CLI.

## Files
- `src/core/indexer.py`
- `src/core/cli.py`
- `tests/test_indexer.py`
- `tests/test_architecture_boundaries.py`

## Todo
- [ ] Implement `src/core/indexer.py`:
  - `index_file(path, workspace_root, lsp_client=None)`: runs Pass 1 (`core.ast` extraction); if `lsp_client` is provided, opens the file in `ty` and resolves `ReferenceSite`s via `definition` / `type_definition`.
  - Map resolved `(uri, line)` targets back to canonical qualified names (`workspace`, `sys.stdlib_module_names`, `site-packages`, or `builtins`) using `core.ast.symbol_at_line`, merging resolved edges into the result.
  - `index_workspace(workspace_root, lsp_client=None)` iterating files from `core.source`.
- [ ] Implement minimal `src/core/cli.py` using stdlib `argparse` with initial subcommands: `index`, `outline`, `read`.
- [ ] Add `tests/test_indexer.py` covering Pass 1 standalone (no `ty`) and Pass 1 + Pass 2 with real `ty` (cross-file calls, inheritance, external library targets).
- [ ] Add `tests/test_architecture_boundaries.py` inspecting Python AST imports across `src/core/`:
  - Assert zero `core.lsp` imports in `src/core/ast/`.
  - Assert zero `ast` or `core.ast` imports in `src/core/lsp/`.
- [ ] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- **No `TypeResolver` protocol or adapter wrappers** — pass `TyLspClient | None` directly in `indexer.py`.
- Keep `indexer.py` purely a thin two-pass composer.

## Verify
```bash
./venv/bin/pytest tests/test_indexer.py tests/test_architecture_boundaries.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
./venv/bin/cbi --help
```
