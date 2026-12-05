# Milestone 01 — Project Setup, Phase 1 Models & Shared Source Frontend

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Align `pyproject.toml` with the `core` layout and Astral `ty`, define Phase 1 Pydantic contracts, and build a shared UTF-8 source/token/AST/symtable frontend.

## Files
- `pyproject.toml`
- `src/core/models.py`
- `src/core/source.py`
- `tests/test_source.py`

## Todo
- [x] Update `pyproject.toml`:
  - Configure `[tool.setuptools.packages.find]` (`where = ["src"]`, `include = ["core*"]`).
  - Set `[project.scripts]` (`cbi = "core.cli:main"`, `cbi-mcp = "core.mcp.server:main"`).
  - Align runtime dependencies (`pydantic>=2.0`, `pydantic-settings>=2.0`, `fastmcp>=4.0`, `mcp>=2.0`, `sqlalchemy>=2.0`, `fastapi>=0.115`, `uvicorn>=0.30`, `websockets>=13.0`, `watchdog>=3.0.0`, `agent-client-protocol>=1.1`, no vector-DB packages) and dev dependencies (`pytest`, `pytest-asyncio`, `ruff`, `ty`).
  - Replace `[tool.pyright]` with `[tool.ty.environment]` (`python = "./venv"`, `python-version = "3.13"`, `extra-paths = ["src"]`) and `[tool.ty.src]`.
  - Clean `[tool.ruff]` excludes (`["tests/fixtures", ".agents", "src/ui"]`) and keep `PLC0415`.
  - Refresh editable install via `./venv/bin/pip install --no-deps --no-build-isolation -e .`.
- [x] Create `src/core/models.py` with **Phase 1 models only** (`ConfigDict(from_attributes=True)` where applicable):
  - `SymbolKind` (8 values): `module`, `class`, `function`, `async_function`, `method`, `async_method`, `field`, `variable`.
  - `EdgeKind` (7 values): `imports`, `inherits`, `calls`, `type`, `raises`, `catches`, `mutates`.
  - `SymbolNode`, `Edge`, `ReferenceSite` (source qualname, edge hint, 1-based line, 0-based UTF-8 column).
  - MCP payload models: `FileOutline`, `OutlineItem`, `SymbolSlice`, `ExternalContract`, `LspResult`.
- [x] Create `src/core/source.py`:
  - Workspace `.py`/`.pyi` discovery (excluding `venv`, `.venv`, `node_modules`, `src/ui`, `__pycache__`, `tests/fixtures`).
  - `SourceDocument`: load raw UTF-8 `bytes` + `str`, lines, SHA-256, and `char_col_to_utf8_col` matching `ast` and `ty`.
  - Shared bundle parsing `tokenize`, `ast.parse(..., type_comments=True)`, and `symtable.symtable`.
  - Token locator mapping `(symbol_or_expr, line)` to exact 1-based `line` and 0-based UTF-8 `col`.
- [x] Add `tests/test_source.py` covering multi-byte UTF-8 columns (`"🚀 café"`), token snapping, and file discovery excludes.
- [x] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- Do **not** add Phase 2 Decision models or Phase 3 ACP models to `models.py` yet.
- Do **not** duplicate `ast.parse` / `tokenize` helpers elsewhere in `core`.

## Verify
```bash
./venv/bin/pytest tests/test_source.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
