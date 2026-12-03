# Phase 4 Spec — Interactive React Agent Control Cockpit (`src/ui/`)

## 1. Goal & Scope

Build the browser-based **Agent Control Cockpit** under `src/ui/` and wire it directly to Phase 3's FastAPI ACP v1 WebSocket bridge (`ws://.../acp`), giving you a unified live workspace where you can:
1. **Prompt and steer Antigravity (`agy acp`)** directly from the UI (sessions, modes, models, cancel, plans, subagents, terminals).
2. **Watch every agent action live on the `@xyflow/react` code & decision graph**—seeing which symbols Antigravity reads, inspects via surgical MCP, modifies, or gets blocked on.
3. **Approve or reject sensitive writes/commands with full context** (diff + impacted graph neighbors + `DecisionRecord` constraints + `<1 ms` `ty` diagnostics).
4. **Verify tool effectiveness and rewind safely** with real-time token-savings telemetry, runtime guardrail toggles, and 1-click per-turn checkpoints.

### Prerequisites & Existing UI Inventory
- **Prerequisites**: Phases 1–3 (`core`, `tools`, and `core.acp.bridge` WebSocket server) complete and verified.
- **Verified Stack Already Installed in [src/ui/package.json](../src/ui/package.json)**:
  - React `19.3.1`, TypeScript `~6.0.3`, Vite `8.3.6`, Tailwind CSS `4.3.5`
  - `@xyflow/react` (`13.0.2`), `react-resizable-panels` (`4.24.1`), `shiki` (`4.6.0`), `lucide-react` (`1.77.0`)
  - Existing UI primitives under `src/ui/src/components/ui/`: `tabs`, `trace`, `code-block`, `message`, `message-scroller`, `alert`, `badge`, `marker`, `collapsible`, `button-group`, `dropdown-menu`, `textarea`, `scroll-area`, `resizable`, `sheet`, `hover-card`
  - Existing shadcn AI design templates in `src/ui/src/examples/`: `chat`, `plan`, `tool`, `confirmation`, `terminal`, `subagent`, `checkpoint`, `context`, `model-selector`, `stack-trace`, `reasoning`

---

## 2. Cockpit Layout Architecture (`react-resizable-panels`)

```text
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Top Control Bar: Session Picker (New/Load/Resume) · Mode · Model · Guardrail Toggles │
│ Telemetry Pill: Tokens Saved · Surgical MCP Ratio · ty Latency · Active Drift Badge  │
├──────────────────────────────────────────────┬───────────────────────────────────────┤
│                                              │ Tabs: [Agent] [Decisions] [Checkpts]  │
│        LIVE CODE & DECISION GRAPH            │ ───────────────────────────────────── │
│             (@xyflow/react)                  │ • Streaming Thoughts & Messages       │
│                                              │ • Interactive Plan Checklist          │
│  • Symbols colored by kind + Decision badges │ • ToolCall Stream (MCP vs raw fs/*)   │
│  • Edge filter pills (11 EdgeKinds)          │ • Subagent Activity & Live Terminal   │
│  • Local-node zoom toggle (kind == 'local')  │                                       │
│  • Live pulse animations from                │ ── Enriched Approval Drawer ───────── │
│    _cbi/graph/activity (Read/Edit/Blocked)   │   Unified Diff (shiki) + Impact Nodes │
│                                              │   + Governing Decisions + ty Diags    │
│  [Bottom Drawer: Selected Symbol Inspector]  │   [Allow Once] [Always] [Reject]      │
│  (Shows read_symbol slice & DecisionRecord)  │ ───────────────────────────────────── │
│                                              │ Prompt Composer + Cancel Turn Button  │
└──────────────────────────────────────────────┴───────────────────────────────────────┘
```

---

## 3. WebSocket ACP v1 Client & State Layer (`src/ui/src/acp/`)

Because `core.acp.bridge` speaks pure official **ACP v1 JSON-RPC 2.0** over WebSocket (using `_meta` and `_cbi/*` extensions cleanly), `src/ui/` needs zero ad-hoc REST polling:

1. **`src/ui/src/acp/types.ts`**: TypeScript mirrors matching `src/core/acp/schema.py` (`InitializeResponse`, `SessionUpdate` discriminated union, `RequestPermissionRequest`, `CreateElicitationRequest`, `PlanEntry`, `ToolCall`, plus `_cbi/*` extension payloads).
2. **`src/ui/src/acp/client.ts`**: WebSocket JSON-RPC 2.0 client managing request/response ID correlation, reconnect handling, standard ACP requests (`initialize`, `session/new`, `session/list`, `session/load`, `session/resume`, `session/close`, `session/prompt`, `session/set_mode`, `session/set_config_option`, `session/cancel`), Agent→Client response dispatch (`RequestPermissionResponse`, `CreateElicitationResponse`), and `_cbi/*` calls (`_cbi/graph/snapshot`, `_cbi/checkpoint/list`, `_cbi/checkpoint/restore`, `_cbi/policy/set`).
3. **`src/ui/src/acp/store.ts`**: Clean React store (reducer/context) tracking sessions, message/thought/tool/subagent timelines, active permission queue, graph node highlights, telemetry counters, active policy settings, and checkpoint list.

---

## 4. Core Cockpit Views & Interactive Features

### A. Live `@xyflow/react` Code & Decision Graph Canvas (`src/ui/src/components/cockpit/GraphCanvas.tsx`)
- Renders modules, classes, functions, methods, properties, and fields from `_cbi/graph/snapshot`.
- **Edge Filters**: Toggle any subset of the 11 `EdgeKind`s (`calls`, `mutates`, `inherits`, `passes`, `returns`, `raises`, `catches`, `imports`, `type`, `reads`, `writes`).
- **Scope Clarity**: Keeps `kind="local"` nodes collapsed by default; double-clicking or toggling `"Show intra-function locals"` inside a callable reveals local alias/mutation/error paths cleanly.
- **Decision Overlays**: Displays `DecisionRecord` badges directly on governing nodes (`Locked` lock icon, `Warning` drift amber ring, `Critical` red ring).
- **Live Agent Activity Highlights**: Driven by `_cbi/graph/activity` notifications so nodes glow distinctly when Antigravity is **reading** (`fs/read_text_file`), **querying surgically** (`read_symbol`/`inspect_lsp`/`query_code_graph`), **editing** (`mutating`), or **blocked** by a guardrail/decision.
- **Click-to-Inspect Drawer**: Selecting any node fetches its collapsed signature/slice and attached `DecisionRecord` + `decision_history`.

### B. Antigravity Session & Timeline Console (`src/ui/src/components/cockpit/AgentConsole.tsx`)
- **Session Controls**: Create new sessions (`cwd` prefilled), browse & resume previous Antigravity sessions (`session/list`, `session/load`, `session/resume`), switch operating mode (`plan`, `auto`, `accept-edits` via `session/set_mode`), pick model / effort (`session/set_config_option`), and abort active turns immediately (`session/cancel`).
- **Surgical Tool Visibility**: Renders `ToolCall` / `ToolCallUpdate` cards with visual distinction between surgical MCP calls (`get_file_outline`, `read_symbol`, `inspect_lsp`, `query_code_graph`, `query_decisions`, `curate_decisions`) and raw `fs/*` or `terminal/*` actions—making it immediately obvious if the agent slipped back into inefficient raw file reads.
- **Plans, Subagents, Elicitations & Live Terminal**:
  - Live `Plan` checklist tracking `pending` / `in_progress` / `completed` steps.
  - Nested `SubagentUpdate` status stream.
  - Interactive ACP `CreateElicitationRequest` modal/card renderer when structured input is requested.
  - Live streaming `terminal/*` output viewer with process exit status and kill control.

### C. Enriched Approval & Contradiction Drawer (`src/ui/src/components/cockpit/ApprovalDrawer.tsx`)
When `session/request_permission` arrives (terminal command, file delete, `Ask Every Edit` write, `locked` `DecisionRecord`, or `critical` decision/rejected-alternative contradiction):
- Highlights affected nodes automatically in `@xyflow/react`.
- Shows syntax-highlighted unified diff via `shiki`.
- Displays governing `DecisionRecord`s (`rationale`, `constraints`, `rejected_alternatives`, `locked` flag) and live `ty` diagnostics from `_meta`.
- Renders the protocol's exact `PermissionOption` buttons (`Allow Once`, `Allow Always`, `Reject Once`, `Reject Always`) plus a quick action to unlock/confirm a decision when intentional architectural evolution happens.

### D. Architectural Decisions & Checkpoints Tabs
- **Decisions Tab**: Search and browse `.cbi/decisions.db`, view `decision_history` timelines, toggle `locked`, inspect active `info` / `warning` / `critical` drifts, or click a symbol to jump straight to its node on the `@xyflow/react` canvas.
- **Checkpoints Tab**: Displays per-turn snapshots (`_cbi/checkpoint/list`) showing files touched and decision cursor, with a **1-click Rewind** button (`_cbi/checkpoint/restore`).

### E. Top Policy & Effectiveness Telemetry Bar (`src/ui/src/components/cockpit/TelemetryBar.tsx`)
- Live metrics fed by `_cbi/telemetry/update`:
  - **Tokens Saved** (surgical MCP reads vs raw file size)
  - **Surgical Efficiency Ratio** (`tools/*` vs raw `fs/read_text_file` & intercepted giant reads)
  - **Warm `ty` Latency** (`<1 ms` diagnostic/type feedback)
- Instant `_cbi/policy/set` toggles:
  - Read Guardrail: `Surgical` (default) | `Observatory` | `Strict MCP Only`
  - Write Policy: `Auto-Approve Clean Edits` | `Ask Every Edit`
  - End-of-Turn Auto-Verification: `On (<=1 bounded check)` | `Off`

---

## 5. Phase 4 Verification Plan

### Automated UI Verification (`src/ui/`)
```bash
cd src/ui && npm run lint && npm run build
```

### Live End-to-End Cockpit Verification
1. Start the Phase 3 WebSocket + Vite Cockpit (`cbi cockpit` or bridge + `npm run dev`).
2. Load the `@xyflow/react` graph of this workspace and verify edge filters, `local` zoom toggle, and Decision badges render cleanly.
3. Submit a prompt from the Cockpit UI to `agy acp`:
   - Confirm `session/update` thoughts, plan steps, and `cbi-mcp` calls stream live and pulse touched nodes on the graph.
   - Verify a `fs/read_text_file` on a large `.py` file triggers the `"surgical"` guardrail nudge in telemetry and guides Antigravity into `read_symbol` / `inspect_lsp`.
   - Trigger a write/terminal permission request and verify the enriched approval drawer shows diff + impacted nodes + `DecisionRecord`s + live `ty` diagnostics, and respond via `Allow` / `Reject`.
   - Click **Rewind** on a turn checkpoint and confirm workspace file contents and graph state revert cleanly.

---

## 6. Phase 4 Definition of Done

- [ ] `src/ui/` `npm run lint` and `npm run build` pass with zero errors or TypeScript warnings.
- [ ] Single-command `cbi cockpit` serves the built UI cleanly over Phase 3's FastAPI WebSocket bridge.
- [ ] Live `agy acp` session, `@xyflow/react` activity pulses, enriched approval cards, guardrail toggles, decision explorer, and 1-click checkpoint rollback are all verified end-to-end.
