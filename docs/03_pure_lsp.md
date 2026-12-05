# Milestone 03 — Pure Astral `ty` JSON-RPC Client (`core/lsp`)

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Build a minimal, standalone `ty server` stdio JSON-RPC client with native UTF-8 coordinates and zero Python `ast` parsing logic.

## Files
- `src/core/lsp/client.py`
- `src/core/lsp/__init__.py`
- `tests/test_lsp.py`

## Todo
- [x] Resolve the `ty` binary deterministically: `Path(sys.executable).parent.resolve() / "ty"` (do not `.resolve()` `sys.executable` before `.parent` on macOS venvs), falling back to `shutil.which("ty")`; raise a clear setup error if missing.
- [x] Implement `TyLspClient` in `src/core/lsp/client.py` using stdlib `subprocess`, `json`, `pathlib.Path.as_uri()`, and `urllib.parse` (`Content-Length` stdio framing).
- [x] Configure `initialize` handshake with:
  - `positionEncoding: "utf-8"`
  - `workspaceFolders` and `capabilities.textDocument.diagnostic`
  - `initializationOptions`: `diagnosticMode` (`"off"` | `"openFilesOnly"`) and `configuration.environment` (`python`, `root`).
- [x] Implement raw LSP protocol methods:
  - `open_document`, `change_document`, `close_document`, plus a context manager for unsaved virtual-buffer checks with clean `didClose` rollback.
  - `definition`, `type_definition`, `hover`, `references`.
  - `call_hierarchy` (`prepareCallHierarchy` + `incomingCalls` / `outgoingCalls`).
  - `diagnostics` (`textDocument/diagnostic`) and dry-run `rename` (`textDocument/rename`).
- [x] Add `tests/test_lsp.py` running against real `./venv/bin/ty`: verify `definition`, `hover`, `references`, `call_hierarchy`, unsaved-buffer `diagnostics` rollback, and dry-run `rename`.
- [x] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- **Zero `ast` or `core.ast` imports** inside `src/core/lsp/`.
- No AST walking, class MRO traversal, or graph construction inside `core/lsp/`.

## Verify
```bash
./venv/bin/pytest tests/test_lsp.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
