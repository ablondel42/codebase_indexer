# Milestone 02 — Pure Static AST Engine (`core/ast`)

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Implement 100% pure static Python AST extraction, rename-tolerant hashing, file outlines, symbol slicing, and external `.py`/`.pyi` contract reading with zero LSP dependencies.

## Files
- `src/core/ast/hashing.py`
- `src/core/ast/extractor.py`
- `src/core/ast/slicer.py`
- `src/core/ast/__init__.py`
- `tests/test_ast.py`

## Todo
- [x] Implement `src/core/ast/hashing.py`:
  - `compute_ast_hash(node, symtable_scope)`: 16-char SHA-256 of normalized `ast.dump` anonymizing local and parameter names via `symtable`.
  - `compute_signature_hash(node)`: 16-char SHA-256 of `ast.unparse` header/signature + base classes.
- [x] Implement `src/core/ast/extractor.py` using standard `ast.NodeVisitor` + `generic_visit()` (~12–15 `visit_*` methods):
  - Extract the 8 `SymbolKind`s (`module`, `class`, `function`, `async_function`, `method`, `async_method`, `field`, `variable`).
  - Extract static edges across the 7 `EdgeKind`s (`imports`, `inherits`, `calls`, `type`, `raises`, `catches`, plus direct attr/subscript/augassign/delete `mutates`).
  - Record unresolved `ReferenceSite`s with exact UTF-8 `(line, col)` coordinates for Pass 2 resolution.
  - Add pure `symbol_at_line(doc, line_1based) -> SymbolNode | None` helper for URI/line mapping in `core.indexer`.
- [x] Implement `src/core/ast/slicer.py`:
  - `get_file_outline(doc, include_private=True, include_docstrings="first_line")` using `ast.unparse` + `ast.get_docstring` with line spans and `ast_hash`.
  - `slice_symbol(doc, target, include_context=True, collapse_class_methods=True)` returning 1-based line-numbered source, referenced `self.*` fields/imports via `symtable`/AST, and collapsed class method signatures.
  - `read_external_contract(file_path, symbol_name)` reusing the same AST signature/outline helpers on stdlib/venv `.py`/`.pyi` files (paired with stdlib `importlib.util.find_spec` module lookup).
- [x] Re-export clean public API in `src/core/ast/__init__.py`.
- [x] Add `tests/test_ast.py` covering extraction, `ast_hash` stability across local renames, outlines, symbol slices, class collapsing, and external contracts (e.g. stdlib / `pydantic`).
- [x] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- **Zero `core.lsp` imports** anywhere under `src/core/ast/`.
- **No manual per-node ASDL dispatch table** — let `ast.NodeVisitor.generic_visit` walk compound statements and expressions.
- **No hardcoded mutating-method or dunder dictionaries**, no getter-alias chains, and no separate external stub module.

## Verify
```bash
./venv/bin/pytest tests/test_ast.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
