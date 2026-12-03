# Phase 3 Spec — Official ACP v1 JSON-RPC 2.0 Controller & Guardrail Bridge (`src/core/acp/`)

## 1. Goal & Scope

Give `cbi` full programmatic control over **Antigravity (`agy acp`)** using the official **Agent Client Protocol (`protocolVersion: 1`, JSON-RPC 2.0)** (`https://agentclientprotocol.com/protocol/v1/schema`), turning the agent from an unmonitored subprocess into an observable, policy-governed runtime with:
1. **100% coverage of all 203 official ACP v1 schema definitions**.
2. **Automatic wiring** of our 8 surgical MCP tools (`cbi-mcp`) and architectural guidelines into every agent session.
3. **Real-time interceptors** (`fs/read_text_file`, `fs/write_text_file`, `session/request_permission`, `terminal/*`) backed by Phase 1's `ty` & AST engine and Phase 2's `.cbi/index.db` + `.cbi/decisions.db`.
4. **Per-turn checkpoints & bounded end-of-turn verification**, streamed over a standard ACP v1 **FastAPI WebSocket bridge** ready for Phase 4's Cockpit UI.

### Prerequisites & Verified Runtime Target
- **Prerequisites**: Phases 1 and 2 (`core.ast`, `core.lsp`, `core.storage`, and 8-tool `tools.server`) implemented and passing.
- **Non-Goals**: React frontend components live in Phase 4 ([04_phase4_cockpit_ui.md](04_phase4_cockpit_ui.md)).
- **Empirically Verified Target (`agy acp`)**: Probed locally against `/Users/arnaud/.local/bin/agy acp` (**Antigravity ACP Server `v1.5.14`**), confirming newline-delimited JSON-RPC 2.0 (`protocolVersion: 1`) with:
  - `loadSession: true`
  - `sessionCapabilities`: `list`, `load`, `resume`, `close`, `additionalDirectories`
  - `promptCapabilities`: `image`, `embeddedContext`
  - `auth.logout`
  - `_meta.antigravity`: `tier`, `systemPrompt.append`

---

## 2. End-to-End Turn Sequence Diagram

```mermaid
sequenceDiagram
    participant UI as "Phase 4: src/ui/ Cockpit"
    participant ACP as "core.acp Controller + WS Bridge"
    participant AGY as "agy acp (stdio NDJSON)"
    participant TOOLS as "cbi-mcp (src/tools/ · 8 tools)"
    participant ENG as "core.storage + core.lsp (ty)"

    UI->>ACP: session/prompt (WebSocket ACP JSON-RPC 2.0)
    Note over ACP: Snapshot turn Checkpoint (files + decision_history cursor)
    ACP->>AGY: session/prompt (mcpServers=[cbi-mcp] & systemPrompt.append injected)
    AGY-->>ACP: session/update (thoughts, plan, subagent, tool_call)
    ACP-->>UI: stream session/update + _cbi/graph/activity
    AGY->>TOOLS: read_symbol / inspect_lsp / query_code_graph / query_decisions
    TOOLS-->>UI: Context Efficiency metrics + Active Graph Nodes
    AGY->>ACP: fs/read_text_file("src/big.py")
    Note over ACP: Surgical Guardrail (>120 lines unbounded) -> return get_file_outline + nudge read_symbol
    AGY->>ACP: session/request_permission + fs/write_text_file
    ACP->>ENG: preview_decision_impact + ty virtual-buffer diagnostics
    ACP-->>UI: RequestPermissionRequest + _meta(diff, graph nodes, decisions, ty diags)
    UI-->>ACP: User Allow / Reject (or Auto-Approve Clean Edits)
    AGY-->>ACP: PromptResponse(stopReason="end_turn")
    Note over ACP: Bounded End-of-Turn Check (<=1 retry if new ty errors or uncurated decisions)
    ACP-->>UI: Turn complete + _cbi/telemetry/update + Checkpoint saved
```

---

## 3. Official ACP v1 Schema Implementation (`src/core/acp/schema.py`)

Official specification reference: `https://agentclientprotocol.com/protocol/v1/schema` (`schema.json` contains **203 `$defs`**).

### Strict Protocol Rules Enforced in Pydantic v2
- **100% 203-Type Parity**: Implement every request, response, notification, capability, content block, update, config option, elicitation, filesystem, terminal, plan, subagent, notice, and extension type defined in `schema.json`:
  - **Envelopes & Unions**: `ClientRequest`, `ClientResponse`, `ClientNotification`, `AgentRequest`, `AgentResponse`, `AgentNotification`, `Error`, `ErrorCode`, `RequestId` (`str | int`, never `null`).
  - **Connection & Auth**: `InitializeRequest`/`Response`, `AuthenticateRequest`/`Response`, `LogoutRequest`/`Response`, `AuthMethod*`, `ClientCapabilities`, `AgentCapabilities`, `Implementation`.
  - **Sessions & Config**: `NewSession*`, `LoadSession*`, `ResumeSession*`, `ListSessions*`, `CloseSession*`, `DeleteSession*`, `PromptRequest`/`Response` (`StopReason`, `ContentBlock`, `TextContent`, `ImageContent`, `AudioContent`, `ResourceLink`, `EmbeddedResource`), `SetSessionMode*`, `SetSessionConfigOption*`, `CancelNotification`, `CancelRequestNotification`, `McpServer*` (`McpServerStdio`, `McpServerHttp`, `McpServerSse`).
  - **Streaming Updates (`SessionUpdate`)**: `ContentChunk`, `ToolCall`, `ToolCallUpdate`, `Plan` / `PlanUpdate` (`PlanItems`, `PlanMarkdown`, `PlanRemoved`), `SubagentUpdate`, `AvailableCommandsUpdate`, `CurrentModeUpdate`, `ConfigOptionUpdate`, `SessionInfoUpdate`, `StateUpdate` (`RunningStateUpdate`, `IdleStateUpdate`, `RequiresActionStateUpdate`, `UnknownStateUpdate`), `CompactionUpdate`, `UsageUpdate`, `Cost`, `Notice`.
  - **Bidirectional Agent→Client Tools & Elicitation**: `ReadTextFile*`, `WriteTextFile*`, `CreateTerminal*`, `TerminalOutput*`, `WaitForTerminalExit*`, `KillTerminal*`, `ReleaseTerminal*`, `RequestPermission*` (`PermissionOption`, `SelectedPermissionOutcome`), `CreateElicitation*`, `CompleteElicitationNotification`.
  - **Extensibility**: `ExtRequest`, `ExtResponse`, `ExtNotification`, `_meta` dicts (supporting W3C `traceparent`/`tracestate`/`baggage` propagation), and **strict rejection of unauthorized custom root fields** on standard spec types (`extra="forbid"`).
- **Wire Casing**: `camelCase` JSON property keys (`populate_by_name=True`, `alias_generator=to_camel` where applicable) paired with exact `snake_case` discriminator literals (`tool_call`, `agent_thought_chunk`, `end_turn`, `allow_once`, etc.).

---

## 4. Subprocess Transport & Session Controller (`transport.py`, `session.py`)

### `src/core/acp/transport.py`
- Async newline-delimited JSON-RPC 2.0 stream reader/writer over subprocess `stdin`/`stdout` (line buffering cleanly handles arbitrarily large tool payloads) plus stderr ring-buffer logging.
- **Concurrent Bidirectional Multiplexer**: Crucially, during an active `session/prompt` turn, `agy acp` sends *incoming* JSON-RPC requests (`fs/read_text_file`, `session/request_permission`, `terminal/create`) **before** resolving the `PromptResponse`. The transport routes pending outgoing request futures by `id` concurrently while dispatching incoming Agent→Client requests and `session/update` notifications asynchronously without head-of-line deadlock.

### `src/core/acp/session.py`
- Launches `/Users/arnaud/.local/bin/agy acp` (or configured binary via `shutil.which("agy")`), executes `initialize`, surfaces `authMethods` (or `authenticate`/`logout` if unauthenticated), and manages active sessions (`new`, `list`, `load`, `resume`, `close`, `delete`, `set_mode`, `set_config_option`, `cancel`).
- **Automatic MCP & Surgical System Prompt Injection**:
  - Every `session/new`, `session/load`, and `session/resume` automatically appends `cbi-mcp` (`tools.server` over `McpServerStdio`) to `mcpServers`.
  - Uses Antigravity's advertised `_meta.antigravity.systemPrompt.append` capability to instruct the agent to inspect code via `get_file_outline` / `read_symbol` / `inspect_lsp` / `query_code_graph` and follow/curate `DecisionRecord`s via `query_decisions` / `preview_decision_impact` / `curate_decisions`.

---

## 5. Surgical Interceptors, Policy Gate, Managed Terminal & Telemetry

### `src/core/acp/interceptors.py`
Intercepts every Agent→Client file and permission request cleanly:

1. **Configurable Surgical Read Guardrail (`fs/read_text_file`)**:
   - Supports three runtime modes toggleable live from UI (`_cbi/policy/set`):
     - **`"surgical"` (Default)**: Small files, non-Python files, and bounded `line`/`limit` reads pass normally. Unbounded `.py` reads exceeding `max_unbounded_py_lines` (default `120`) automatically return the compact `get_file_outline` skeleton (lines + signatures + `ast_hash` + decision badges) plus a clear instruction to fetch specific bodies via `read_symbol` or `inspect_lsp`.
     - **`"observatory"`**: Always returns the raw file text, highlights touched nodes in the graph, and logs inefficient token-waste warnings to telemetry.
     - **`"strict_mcp_only"`**: Rejects `fs/read_text_file` on `.py` files with an explicit message directing the agent to `get_file_outline` / `read_symbol` / `inspect_lsp`.
   - Emits `_cbi/graph/activity` notifications so `src/ui/` illuminates read symbols/files live in the graph.

2. **Smart Policy Gate & Enriched Permission Cards (`session/request_permission`, `fs/write_text_file`)**:
   - **Auto-approve safe reads/MCP calls** transparently so velocity stays high.
   - **Configurable Edit Gate**: Toggleable between `"auto_clean"` (**Auto-Approve Clean Edits** — prevents deadlock during multi-file refactors when File A temporarily misses an import from File B) and `"ask_every_edit"` (**Ask Every Edit**).
   - **Mandatory Human Pause in Cockpit UI**: *Always* pauses and forwards `RequestPermissionRequest` to `src/ui/` when a tool call involves `terminal/create`, file deletions, touching a **`locked` `DecisionRecord`**, or triggering a **`critical` decision / rejected-alternative contradiction**.
   - **Enriched `_meta` on Approval Cards**: Attaches `{unified_diff, impacted_graph_nodes, governing_decisions, decision_drift_report, ty_diagnostics}` so the developer sees architectural and type consequences *before* approving.

3. **Context-Efficiency Telemetry (`_cbi/telemetry/update`)**:
   - Tracks prompt tokens / cost (`UsageUpdate`), estimated tokens saved via `get_file_outline`/`read_symbol` vs full reads, surgical MCP call count vs intercepted/blocked giant reads, and `inspect_lsp` warm latencies.

### `src/core/acp/terminal.py`
Full official ACP `terminal/*` host implementation:
- `terminal/create` — Spawns command safely inside workspace `cwd`, captures stdout/stderr with byte-limit truncation from the head (`outputByteLimit`), returns `terminalId`.
- `terminal/output`, `terminal/wait_for_exit`, `terminal/kill`, `terminal/release` — Streams live chunks over `_cbi/terminal/output` and forcefully terminates active child processes if `session/cancel` fires.

---

## 6. Per-Turn Checkpoints & Bounded End-of-Turn Verification (`checkpoints.py`)

1. **Pre-Turn Snapshot**: Before forwarding `session/prompt`, records a turn checkpoint with `turn_id`, timestamp, prompt preview, `.cbi/decisions.db` `decision_history` cursor ID, and pre-edit snapshots of files modified during that turn.
2. **1-Click Rollback (`_cbi/checkpoint/list`, `_cbi/checkpoint/restore`)**: Restores modified workspace files cleanly and appends a rollback event to `decisions.db` / re-syncs `.cbi/index.db`.
3. **Bounded End-of-Turn Auto-Verification (Toggleable)**:
   - When `agy acp` resolves `PromptResponse(stopReason="end_turn")` on a turn that modified `.py` files:
     - Runs live `ty` diagnostics (`core.lsp`) on modified `.py` files.
     - Runs `preview_decision_impact` (`core.storage`) to detect unresolved `warning`/`critical` drifts or newly created classes/functions/modules missing a `DecisionRecord`.
     - If issues remain, `core.acp` automatically issues **at most 1 bounded follow-up `session/prompt`** with the exact `ty` diagnostics / uncurated symbols so turns finish clean without runaway retry loops.

---

## 7. FastAPI WebSocket Bridge (`src/core/acp/bridge.py`)

Runs an ASGI `FastAPI` + `uvicorn` server exposing:
- **`WS /acp`**: Pure bidirectional **ACP v1 JSON-RPC 2.0** relay between `src/ui/` and `core.acp`, delivering standard `SessionNotification`s, `RequestPermissionRequest`s, and `CreateElicitationRequest`s plus official ACP `_`-prefixed Cockpit extensions:
  - `_cbi/graph/snapshot` (request) — Initial/filtered nodes, edges, and decision badges for `@xyflow/react`.
  - `_cbi/graph/activity` (notification) — Real-time symbol state pulses (`reading` / `inspecting` / `mutating` / `impacted` / `blocked`).
  - `_cbi/telemetry/update` (notification) — Token savings, tool efficiency, and `ty` latency metrics.
  - `_cbi/checkpoint/list` & `_cbi/checkpoint/restore` (requests) — Turn snapshot listing and 1-click rollback.
  - `_cbi/policy/set` (request) — Live toggles for Read Guardrail (`surgical` / `observatory` / `strict_mcp_only`), Edit Gate (`auto_clean` / `ask_every_edit`), and End-of-Turn Auto-Verification.
- **Static Asset Serving (Phase 4)**: Serves built `src/ui/dist/` for single-command Cockpit startup (`cbi cockpit`).

---

## 8. Phase 3 Automated Verification

```bash
./venv/bin/pytest
./venv/bin/ty check
./venv/bin/ruff check src tests
```

### Required Test Suite Coverage (`tests/`)
1. **ACP v1 Schema Completeness Test**: Loads official ACP v1 `schema.json` (`$defs` count = `203`) and asserts 1:1 model/type coverage in `core.acp.schema`, including strict `extra="forbid"` rejection of unauthorized root fields, `camelCase` aliases, and `_meta` / W3C trace preservation.
2. **Concurrent Bidirectional Transport Test**: Mock NDJSON agent script simulates a streaming `session/prompt` that concurrently calls `fs/read_text_file`, `terminal/create`, and `session/request_permission` before resolving `end_turn`—verifying zero deadlock and clean `session/cancel` propagation.
3. **Surgical Interception & Policy Gate Tests**:
   - Verify unbounded `>120`-line `.py` read returns collapsed outline + nudge in `"surgical"` mode, full file + warning telemetry in `"observatory"` mode, and block in `"strict_mcp_only"` mode.
   - Verify `locked` `DecisionRecord` / critical contradiction forces a pause in `session/request_permission` with enriched `_meta` (diff + graph nodes + `ty` diagnostics).
4. **Checkpoint Rollback & Bounded End-of-Turn Retry Test**: Verify pre-turn file + decision cursor snapshot restores cleanly on `_cbi/checkpoint/restore`, and bounded verification fires at most `1` follow-up prompt when type errors or uncurated decisions remain.
5. **Live `agy acp` Handshake & Bridge Test**: Real subprocess `initialize` test against `/Users/arnaud/.local/bin/agy acp` (if binary present in environment) + FastAPI `WebSocket` ACP roundtrip test.

---

## 9. Phase 3 Definition of Done

- [ ] All 203 official ACP v1 schema definitions validated in `src/core/acp/schema.py` via automated completeness test.
- [ ] `core.acp` launches `agy acp` (`v1.5.14`), auto-injects `cbi-mcp` + surgical system instructions, enforces read/write/decision/terminal policies, snapshots turn checkpoints, and relays pure ACP v1 JSON-RPC 2.0 over WebSocket.
- [ ] `./venv/bin/pytest`, `./venv/bin/ty check`, and `./venv/bin/ruff check src tests` all exit `0`.
