# Milestone 09 — Official ACP v1 SDK Host, Interceptors & Terminal

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Drive Antigravity (`agy acp`) programmatically using the official `agent-client-protocol` Python SDK with automatic `cbi-mcp` injection, read/write guardrails, enriched permission cards, and managed `terminal/*`.

## Files
- `src/core/acp/session.py`
- `src/core/acp/interceptors.py`
- `src/core/acp/terminal.py`
- `tests/test_acp_session.py`

## Todo
- [ ] Implement `src/core/acp/session.py` on installed `agent-client-protocol` (`1.1.0`) using `acp.spawn_agent_process`, an `acp.Client` subclass, `ClientSideConnection` (`initialize`, `authenticate`, `logout`, `new_session`, `list_sessions`, `load_session`, `resume_session`, `close_session`, `delete_session`, `set_session_mode`, `set_config_option`, `prompt`, `cancel`), and `acp.contrib.session_state.SessionAccumulator`:
  - Launch `agy acp` (resolved via `shutil.which("agy")`).
  - Auto-inject `cbi-mcp` (`McpServerStdio`) and concise MCP tool instructions via `_meta.antigravity.systemPrompt.append` on every session.
- [ ] Implement `src/core/acp/interceptors.py` wired into `acp.Client` callbacks (`read_text_file`, `write_text_file`, `request_permission`, `session_update`), reusing `acp.schema`, `acp.contrib.tool_calls.ToolCallTracker`, and `acp.contrib.permissions.PermissionBroker` where helpful:
  - `fs/read_text_file` modes: `outline` (default: unbounded `.py` >120 lines returns `get_file_outline` + `read_symbol` hint), `observatory` (passthrough + warning telemetry), `mcp_only` (rejects `.py` reads).
  - `fs/write_text_file` & `session/request_permission` gate (`auto_clean` vs `ask_every_edit`; always pause on `terminal/create`, file deletes, `locked` decisions, or `critical` drift) attaching enriched `_meta` (`difflib.unified_diff`, impacted graph nodes, governing decisions, `<1 ms` `ty` diagnostics).
  - Telemetry counters tracking tokens saved, MCP vs raw read counts, and `ty` latency.
- [ ] Implement `src/core/acp/terminal.py` backing `acp.Client` callbacks (`create_terminal`, `terminal_output`, `wait_for_terminal_exit`, `kill_terminal`, `release_terminal`) with `outputByteLimit` head truncation and cancellation cleanup.
- [ ] Add `tests/test_acp_session.py` with a mock ACP agent subprocess (plus optional live `agy acp` handshake check when present).
- [ ] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- **Never hand-write ACP schema models or a custom stdio JSON-RPC multiplexer** — use the official `agent-client-protocol` SDK directly.
- Use stdlib `difflib.unified_diff` rather than custom diff generators.

## Verify
```bash
./venv/bin/pytest tests/test_acp_session.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
