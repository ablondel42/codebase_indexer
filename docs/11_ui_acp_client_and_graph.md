# Milestone 11 — UI WebSocket ACP Client, Cockpit Shell & Live Graph

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Connect `src/ui/` to the `WS /acp` bridge and render the resizable Cockpit layout, telemetry bar, and live `@xyflow/react` code & decision graph.

## Files
- `src/ui/src/acp/types.ts`
- `src/ui/src/acp/client.ts`
- `src/ui/src/acp/store.ts`
- `src/ui/src/components/cockpit/TelemetryBar.tsx`
- `src/ui/src/components/cockpit/GraphCanvas.tsx`
- `src/ui/src/App.tsx`

## Todo
- [ ] Create `src/ui/src/acp/`:
  - `types.ts`: TypeScript types for ACP v1 JSON-RPC messages and `_cbi/*` extension payloads (reusing `@agentclientprotocol/sdk` types if compatible).
  - `client.ts`: WebSocket JSON-RPC 2.0 client with ID correlation, reconnect handling, and extension helpers (`_cbi/graph/snapshot`, `_cbi/checkpoint/*`, `_cbi/policy/set`).
  - `store.ts`: React context/reducer managing sessions, streamed updates, permission queue, graph highlights, telemetry, policies, and checkpoints.
- [ ] Wire Cockpit shell in `src/ui/src/App.tsx` using installed `react-resizable-panels` and `src/ui/src/components/ui/` primitives.
- [ ] Build `TelemetryBar.tsx` (session/mode/model pickers, read/write/post-turn policy toggles, token-savings & `ty` latency pills).
- [ ] Build `GraphCanvas.tsx` using `@xyflow/react`:
  - Render nodes/edges from `_cbi/graph/snapshot` with filter toggles for the 7 `EdgeKind`s.
  - Display decision badges (`locked`, `warning`, `critical`) and live `_cbi/graph/activity` node highlights.
  - Add click-to-inspect symbol/decision bottom drawer.
- [ ] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- Reuse existing shadcn primitives in `src/ui/src/components/ui/` — do not install redundant UI component libraries.

## Verify
```bash
cd src/ui && npm run lint && npm run build
```
