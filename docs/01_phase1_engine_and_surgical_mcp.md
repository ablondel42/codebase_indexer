# Phase 1 Spec — Deterministic Python AST + Astral `ty` Engine & Stateless Surgical MCP

## 1. Goal & Scope

Build the pure analysis engine under `src/core/` and the stateless surgical FastMCP tools under `src/tools/` so that **without needing any database yet**:
1. Every Python 3.13 syntax construct, lexical scope, implicit dunder protocol, constructor target, type binding, and state mutation (`"mutates"`) resolves deterministically into validated `SymbolNode`s and `Edge`s.
2. Any coding agent connected via MCP can immediately inspect files surgically (`get_file_outline`, `read_symbol`, `inspect_lsp`) instead of dumping whole files or digging through `venv/lib/python3.13/site-packages`.

### Prerequisites & Non-Goals
- **Prerequisites**: Repository clean state with `src/core/` and `src/tools/`, Python `>=3.11` (`./venv` runs Python 3.13 with `ty 0.0.110`, `fastmcp 4.2.1`, `mcp 2.3.0`, `pydantic 2.14.3`, `pytest 9.2.0`, `ruff 0.17.5`).
- **Explicit Non-Goals (Deferred to Later Phases)**:
  - No SQLite database persistence, FTS5 search, `sqlite-vec` embeddings, or Decision curation storage yet (Phase 2).
  - No ACP v1 JSON-RPC controller or WebSocket Cockpit UI yet (Phases 3–4).
- **Mandatory Code Hygiene**: Follow every rule in [00_overview.md](00_overview.md#global-engineering-guardrails-apply-to-every-phase) (top-level imports only, zero `try / except ImportError` shims, zero `# noqa: F401`).

---

## 2. Project Configuration (`pyproject.toml`)

Update [pyproject.toml](../pyproject.toml) first so tooling, editable imports, scripts, and Astral `ty` match the runtime environment:

- **Aligned dependencies**: Ensure `pydantic>=2.0`, `pydantic-settings>=2.0`, `fastmcp>=4.0`, `mcp>=2.0`, `sqlite-vec>=0.1.9`, `fastapi>=0.115`, `uvicorn>=0.30`, `websockets>=13.0` are declared explicitly, plus `dev` dependencies (`pytest>=8.0`, `pytest-asyncio>=0.23`, `ruff>=0.4`, `ty`).
- **Package discovery**:
  ```toml
  [tool.setuptools.packages.find]
  where = ["src"]
  include = ["core*", "tools*"]
  ```
- **Console scripts**:
  ```toml
  [project.scripts]
  cbi = "core.cli:main"
  cbi-mcp = "tools.server:main"
  ```
- **Clean Ruff excludes**: Remove stale `"src/cbi/ast/mock.py"`, keeping `extend-exclude = ["tests/fixtures", ".agents", "src/ui"]` and rule `PLC0415` active.
- **Replace `[tool.pyright]` with Astral `ty` config** (already verified `All checks passed!` locally on `./venv/bin/ty check`):
  ```toml
  [tool.ty.environment]
  python = "./venv"
  extra-paths = ["src"]

  [tool.ty.src]
  include = ["src", "tests"]
  exclude = ["tests/fixtures", ".agents", "venv", "src/ui", "**/__pycache__"]
  ```

---

## 3. Domain Data Contracts (`src/core/models.py`)

Define frozen/validated Pydantic v2 contracts used across the entire pipeline.

### A. Complete 14 `SymbolKind` Values
Every Python named entity maps deterministically to one of **14 `SymbolKind`s**:

| Category | `SymbolKind` Values | Concrete Example | Track `ast_hash`? |
| :--- | :--- | :--- | :---: |
| **Scopes & Callables** | `module`, `class`, `function`, `async_function`, `method`, `async_method`, `property` | `class Worker:`, `@property def ready(self):` | Yes (rename-tolerant) |
| **Members & Signatures** | `parameter`, `field`, `type_alias`, `type_param` | `self.queue`, `type UserId = int`, `def f[T]()` | Yes |
| **Module/Class Values** | `constant`, `variable` | `TIMEOUT = 30`, `registry = {}` | Only non-trivial expressions |
| **Function Locals** | `local` | `payload = normalize(raw)` inside `def save()` | `None` (avoids churn noise) |

**Why keep `local` nodes in the graph?**
If a bug or crash passes through an intermediate local variable:
```python
def save_user(raw: dict) -> None:
    payload = normalize(raw)   # kind="local", qualname="users.save_user.payload"
    write_db(payload)          # edge: payload -> passes -> write_db.data
```
Omitting `payload` breaks dataflow and exception tracing between `raw` and `write_db`. Keeping `payload` as `kind="local"` with `ast_hash=None` preserves complete traces while letting default search/outline/UI views hide locals cleanly (`kind != 'local'`).

### B. Complete 11 `EdgeKind` Values
Every semantic relationship collapses cleanly into **11 orthogonal `EdgeKind`s**:

`imports` · `inherits` · `type` · `calls` · `passes` · `returns` · `raises` · `catches` · `reads` · `writes` · `mutates`

- **`returns`**: Covers `return`, `yield`, and `yield from` (preserving generator/coroutine flow).
- **`raises`**: Covers both explicit `raise` and `assert` (`builtins.AssertionError`).
- **`catches`**: Covers both `except` and Python 3.11+ `except*` (`ExceptionGroup`).
- **`passes`**: Links call arguments (positional, keyword, `*args`, `**kwargs`) to target parameter or class-field symbols.

### C. Dual Hashes (`ast_hash` & `graph_signature_hash`)
- **`ast_hash` (16-char SHA-256)**: Canonical AST hash computed via `symtable` identifier normalization—parameters and local variables inside callables are normalized to `$p0`, `$l0`, etc. Formatting edits or renaming loop variables keep the **identical `ast_hash`**, and moving/renaming an untouched function preserves its hash so Phase 2 decisions auto-reattach cleanly. Trivial singletons (`0`, `1`, `True`, `False`, `""`, `None`) and `local` nodes carry `ast_hash=None`.
- **`graph_signature_hash` (16-char SHA-256)**: Hashes only a symbol's **external contract**—parameter names/annotations/defaults, return annotation, `inherits`, `raises`, and key outbound `calls`/`mutates` targets. Cleanly distinguishes internal body refactors from public contract changes.

### D. Phase 1 Surgical MCP & Phase 2-Ready Decision Models
Also define validated models in `models.py` so Phases 1 and 2 share exact schemas from day one:
- `FileOutline`, `OutlineSymbol` (collapsed structural view + line spans + `ast_hash`)
- `SymbolSlice` (1-based line-numbered source + smart `referenced_context`)
- `ExternalContract` (canonical qualname, MRO, fields, signatures, `@overload`s, concise docstring)
- `LspInspectionResult` (`type_info`, `references`, `call_hierarchy`, `diagnostics`, `rename_preview`)
- `DecisionRecord`, `DecisionHistoryEntry`, `DecisionDriftReport` (Phase 2 schemas declared cleanly here so `core.models` stays the single contract hub).

---

## 4. Shared Compiler Frontend (`src/core/source.py`)

Both `core.ast` and `core.lsp` and `tools` import `core.source`—zero duplicate parsing code.

### Responsibilities
1. **Workspace Discovery**: Enumerate Python `.py`/`.pyi` files cleanly while respecting excludes (`venv`, `.venv`, `node_modules`, `src/ui`, `__pycache__`, `tests/fixtures`).
2. **UTF-8 Source & Byte Offset Table (`SourceDocument`)**:
   - Read source once as raw UTF-8 `bytes` + decoded `str`.
   - Maintain per-line UTF-8 byte offsets matching Python `ast` (`col_offset`, `end_col_offset`) and Astral `ty` (`positionEncoding: "utf-8"`).
   - **Example**: In `msg = "🚀 café"; hit = target()`, column positions *after* `"🚀 café"` map exact UTF-8 byte columns cleanly without UTF-16 surrogate drift.
3. **Token, AST & Scope Bundle**: Parse `tokenize.tokenize(...)`, `ast.parse(..., type_comments=True)`, and `symtable.symtable(...)` together and attach helpful helper lookups.
4. **UTF-8 Token Auto-Snapper**: Given `(file_path, symbol_or_expr, line=None)`—such as `"self.fetch"` on line `7`—locate the exact identifier/attribute token using `tokenize` + `ast` and return exact 0-based UTF-8 `(line, character)` coordinates ready for Astral `ty`. That frees MCP agents from ever having to count character offsets manually.

---

## 5. Managed Astral `ty` Client (`src/core/lsp/`)

### `src/core/lsp/client.py`
Manages a reusable `ty server` JSON-RPC subprocess over stdio (`Content-Length` framing):

- **Binary Resolution**: `Path(sys.executable).resolve().with_name("ty")`, falling back to `shutil.which("ty")`; raise a clear setup error if missing.
- **Initialization Handshake**:
  ```json
  {
    "capabilities": { "general": { "positionEncodings": ["utf-8"] } },
    "initializationOptions": {
      "diagnosticMode": "off | openFilesOnly",
      "configuration": {
        "environment": {
          "python": "<resolved venv path>",
          "root": ["<workspace>/src", "<workspace>"]
        }
      }
    }
  }
  ```
  - **Bulk indexing mode** uses `"diagnosticMode": "off"` for maximum throughput (`0.16–0.55 ms` warm lookups measured on `./venv/bin/ty` `0.0.110`).
  - **Interactive MCP mode (`inspect_lsp`)** uses `"diagnosticMode": "openFilesOnly"` so `textDocument/diagnostic` runs on demand in `<1 ms` (`0.60 ms` measured) without noisy background indexing.
- **Supported LSP Operations (All Verified on `ty 0.0.110`)**:
  - `textDocument/didOpen`, `textDocument/didChange`, `textDocument/didClose` (supports virtual `unsaved_content` checks with instant disk-clean rollback).
  - `textDocument/definition`, `textDocument/typeDefinition`, `textDocument/declaration`, `textDocument/hover`.
  - `textDocument/references`, `textDocument/prepareCallHierarchy` + `callHierarchy/incomingCalls` + `outgoingCalls`.
  - `textDocument/diagnostic`, `textDocument/rename` (dry-run preview returning `WorkspaceEdit` without writing disk).
- **Documented `ty 0.0.110` Hybrid Fallbacks**:
  - Empirical testing showed `ty` returns `[]` directly on `AugAssign` (`a += 'x'`), `Subscript` (`a['k'] = 1`), and `MatchClass` keyword attrs (`case Pt(x=vx):`). `core.lsp` detects these sites and queries `typeDefinition` on the receiver/subject expression (`a` or `Pt`), then resolves `__iadd__`/`__setitem__`/field attribute via MRO.
  - `ty` resolves typeshed stubs under `~/.cache/ty/vendored/typeshed/...` and third-party libraries under `venv/lib/python3.13/site-packages/...`; canonical URI → qualname normalization handles all three roots (`workspace`, `stdlib`/typeshed, `site-packages`).

### `src/core/lsp/stubs.py`
1. **Mutating Method Rules from `.pyi` / Stdlib**: Parses or caches known receiver-mutating signatures from `.pyi` stubs and builtin containers (e.g., `list.append`, `list.extend`, `list.sort`, `dict.update`, `dict.setdefault`, `set.add`, `bytearray.extend`) to power Layer 5 of `"mutates"` detection.
2. **Compact External API Contract Extractor**: When `read_symbol` targets a stdlib or `.venv` third-party symbol (e.g., `pydantic.BaseModel` or `fastmcp.FastMCP.tool`), parses only the resolved file/stub AST to build a concise `ExternalContract` (canonical qualname, MRO bases, public fields, method signatures, `@overload` variants, first-paragraph docstrings)—**never** returning raw third-party method bodies.

---

## 6. 100% Python 3.13 AST & Flow Extractor (`src/core/ast/`)

Suggested internal split for shallow functions and zero duplication:
- `src/core/ast/grammar.py` — Complete ASDL dispatch tables covering all `28 stmt`, `27 expr`, `8 pattern`, `3 type_param`, and `1 excepthandler` classes (zero silent `else: pass`).
- `src/core/ast/hashing.py` — `symtable`-backed `$p0`/`$l0` AST normalization (`ast_hash`) and `graph_signature_hash`.
- `src/core/ast/protocols.py` — Dual constructor wiring + Level A implicit Python Data Model resolution.
- `src/core/ast/mutations.py` — 5-layer `"mutates"` resolver + local/getter alias tracing.
- `src/core/ast/extractor.py` — Public entrypoints: `extract_file_graph(...)`, `build_file_outline(...)`, `extract_symbol_slice(...)`.

### Core Extraction Rules
1. **Canonical External & `builtins` Resolution**: Never drop unknown stdlib/venv/`builtins` calls; map `open(...)` → `builtins.open`, `except ValueError:` → `builtins.ValueError`, `subprocess.Popen` → `subprocess.Popen`, `pydantic.BaseModel` → `pydantic.main.BaseModel`.
2. **Dual Constructor Wiring**: Calling `FastWorker(cfg)` emits:
   - `"calls"` → `FastWorker`, **AND**
   - `"calls"` → resolved MRO `__new__` / `__init__` (e.g., `BaseWorker.__init__`), plus `"passes"` edges from arguments to parameters/fields.
3. **Implicit Data Model Protocols (Level A)**:
   - `with` / `async with` → `__enter__` / `__exit__` / `__aenter__` / `__aexit__`
   - `for` / `async for` → `__iter__` / `__next__` / `__aiter__` / `__anext__`
   - Operators & subscripts: `|` (`__or__`/`__ror__`), `/` (`__truediv__`), `x[k]` (`__getitem__`/`__setitem__`/`__delitem__`)
   - Callable instances: `fn_obj(x)` → `__call__`
   - Subclass hooks & custom descriptors: `__init_subclass__`, `__get__`/`__set__`/`__delete__`
   - Resolves for both repo classes and external libraries (`sqlite3.Connection.__exit__`), skipping primitive `builtins` math/comparison/loop noise (`1 + 2`, `for i in range(n)`).
4. **5-Layer `"mutates"` Detection**:
   - **Layer 1**: Direct attr/subscript writes & deletes (`obj.attr = x`, `del obj.attr`, `items[i] = x`, `del cache[k]`).
   - **Layer 2**: `AugAssign` (`+=`, `|=`, etc.) via `ty` `typeDefinition` + MRO `__i<op>__`.
   - **Layer 3**: Local alias chains (`alias = state.queue; alias.append(job)` → emits `"mutates"` on `state.queue`).
   - **Layer 4**: Getter return aliases (`worker.get_items().append(job)` traces return edge of `get_items` back to the field/container).
   - **Layer 5**: `.pyi` stub receiver rules (`stubs.py`) + internal call propagation when helper functions mutate passed parameters.

---

## 7. Phase 1 Stateless Surgical FastMCP Server (`src/tools/`)

Create the MCP package (`src/tools/__init__.py`, `src/tools/server.py`, plus focused handler module `src/tools/surgical.py`) using top-level `from fastmcp import FastMCP` (installed: `fastmcp 4.2.1`, verified `FastMCP.tool` and `FastMCP.run`).

### Tool 1: `get_file_outline(path, include_private=True, include_docstrings="first_line")`
- Parses `.py` files (or summarized package directory) via `core.source` + `core.ast`.
- Returns module imports, top-level constants/type aliases, classes (with bases/decorators), fields, and callable signatures with exact `start_line`–`end_line` spans and `ast_hash`—collapsing every callable body to `...`.
- **Example savings**: Turns an 800-line Python module (~4,000 tokens) into ~35 structured lines with exact edit anchors.

### Tool 2: `read_symbol(targets, include_context=True, collapse_class_methods=True)`
- **For workspace targets** (`"mod.Cls.method"`, `"src/core/foo.py::bar"`, or line anchor):
  - Returns exact AST source prefixed with 1-based line numbers (`142 | def run(self):`), plus `ast_hash` and `graph_signature_hash`.
  - When `include_context=True`: uses `core.ast` + `symtable` to append *only* referenced `self.*` class fields and module imports/constants needed to understand or edit the symbol.
  - When targeting a **class** with `collapse_class_methods=True` (default): shows class header, bases, fields, `__init__`, and collapsed method signatures (`def run(self) -> None: ... [L45-L92]`) instead of dumping huge classes.
- **For stdlib / `.venv` external targets** (compact external contract):
  - Uses `core.lsp` + `core.lsp.stubs` to return a collapsed `ExternalContract` (qualname, MRO, fields, signatures, `@overload`s, concise docstrings)—never dumping `site-packages` source bodies.

### Tool 3: `inspect_lsp(action, file_path, symbol_or_expr=None, line=None, column=None, new_name=None, unsaved_content=None)`
- Connects to managed `ty server` (`diagnosticMode="openFilesOnly"`).
- Uses `core.source` **Token Auto-Snapping** whenever `symbol_or_expr` is supplied so agents never have to count byte columns.
- Supports temporary `unsaved_content` (`didOpen` → query → `didClose` rollback).
- **Supported `action` values**:
  - `"type_info"`: Combined `hover` + `definition` + `typeDefinition` (e.g., `bound method Self@load_all.fetch(key: str) -> list[int]`).
  - `"references"`: Workspace reference locations with pagination + 1-line previews.
  - `"call_hierarchy"`: `prepareCallHierarchy` + `incomingCalls` / `outgoingCalls`.
  - `"diagnostics"`: On-demand `ty` type diagnostics (`invalid-assignment`, unused warnings, etc.) in `<1 ms`.
  - `"rename_preview"`: Dry-run `textDocument/rename` `WorkspaceEdit` preview without modifying files on disk.

---

## 8. Phase 1 Automated Verification

All checks must pass green before moving to Phase 2:

```bash
./venv/bin/pytest
./venv/bin/ty check
./venv/bin/ruff check src tests
```

### Required Test Suite Coverage (`tests/`)
1. **ASDL Completeness Test**: Enumerates every `stmt`, `expr`, `pattern`, `type_param`, and `excepthandler` subclass in runtime Python `ast` and asserts every node has an explicit handler in `core.ast.grammar`.
2. **Semantic Extraction Golden Suite**: Closures, comprehensions + `:=` (`NamedExpr`), generators (`yield`/`yield from`), async functions/loops/`async with`, `match`/`case` patterns (including `MatchClass` kwargs), `try`/`except*`, `@property` & custom descriptors, `__call__`, `__init_subclass__`, operator dunders (`|`, `/`, `[]`), dual constructor wiring, canonical `builtins`/`stdlib`/`site-packages` resolution, and all 5 `"mutates"` layers.
3. **Hashing & UTF-8 Fidelity**: Confirms `ast_hash` stability across internal variable renames/reformatting vs real semantic edits, and exact byte alignment after multi-byte characters (`"🚀 café"`).
4. **Live `ty server` & Surgical FastMCP Integration Tests**:
   - Real `ty server` checks with `src/` layout + `site-packages` (`pydantic.BaseModel` / `fastmcp.FastMCP`).
   - End-to-end tests for `get_file_outline`, `read_symbol` (method collapsing, smart referenced context, collapsed `.venv` external contract), and `inspect_lsp` (token auto-snapping, `unsaved_content` error detection + clean `didClose` rollback, `references`, `call_hierarchy`, `rename_preview`).

---

## 9. Phase 1 Definition of Done

- [ ] `pyproject.toml` updated for `core` + `tools` + `[tool.ty]` and zero `[tool.pyright]`.
- [ ] `core.source`, `core.models`, `core.lsp`, `core.ast`, and `tools.server` implemented with top-level imports only and zero silent `ImportError` fallbacks.
- [ ] `./venv/bin/pytest`, `./venv/bin/ty check`, and `./venv/bin/ruff check src tests` all exit `0`.
- [ ] You can start `cbi-mcp` cleanly and verify `get_file_outline`, `read_symbol`, and `inspect_lsp` on real files in this workspace.
