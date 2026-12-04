# Milestone 03 — Pure Astral `ty` JSON-RPC Client (`core/lsp`)

## Goal
Build a minimal, standalone `ty server` stdio JSON-RPC client with native UTF-8 coordinates and zero Python `ast` parsing logic.

## Files
- `src/core/lsp/client.py`
- `src/core/lsp/__init__.py`
- `tests/test_lsp.py`

## Todo
- [ ] Resolve the `ty` binary deterministically: `Path(sys.executable).parent.resolve() / "ty"` (do not `.resolve()` `sys.executable` before `.parent` on macOS venvs), falling back to `shutil.which("ty")`; raise a clear setup error if missing.
- [ ] Implement `TyLspClient` in `src/core/lsp/client.py` using stdlib `subprocess`, `json`, `pathlib.Path.as_uri()`, and `urllib.parse` (`Content-Length` stdio framing).
- [ ] Configure `initialize` handshake with:
  - `positionEncoding: "utf-8"`
  - `workspaceFolders` and `capabilities.textDocument.diagnostic`
  - `initializationOptions`: `diagnosticMode` (`"off"` | `"openFilesOnly"`) and `configuration.environment` (`python`, `root`).
- [ ] Implement raw LSP protocol methods:
  - `open_document`, `change_document`, `close_document`, plus a context manager for unsaved virtual-buffer checks with clean `didClose` rollback.
  - `definition`, `type_definition`, `hover`, `references`.
  - `call_hierarchy` (`prepareCallHierarchy` + `incomingCalls` / `outgoingCalls`).
  - `diagnostics` (`textDocument/diagnostic`) and dry-run `rename` (`textDocument/rename`).
- [ ] Add `tests/test_lsp.py` running against real `./venv/bin/ty`: verify `definition`, `hover`, `references`, `call_hierarchy`, unsaved-buffer `diagnostics` rollback, and dry-run `rename`.

## Guardrails
- **Zero `ast` or `core.ast` imports** inside `src/core/lsp/`.
- No AST walking, class MRO traversal, or graph construction inside `core/lsp/`.

## Verify
```bash
./venv/bin/pytest tests/test_lsp.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
