# Milestone 12 — UI Agent Console, Approval Drawer, Decisions & Checkpoints

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Complete the Cockpit UI with interactive agent controls, enriched permission cards, decision/checkpoint explorers, and full end-to-end verification against `agy acp`.

## Files
- `src/ui/src/components/cockpit/AgentConsole.tsx`
- `src/ui/src/components/cockpit/ApprovalDrawer.tsx`
- `src/ui/src/components/cockpit/DecisionsTab.tsx`
- `src/ui/src/components/cockpit/CheckpointsTab.tsx`

## Todo
- [ ] Build `AgentConsole.tsx` following `src/ui/src/examples/` patterns:
  - Prompt composer + `session/cancel` button, streaming messages & thoughts, interactive `Plan` checklist, `SubagentUpdate` timeline, and `Elicitation` dialog.
  - `ToolCall` cards visually separating `cbi-mcp` calls from raw `fs/*` and `terminal/*` actions, plus live streaming `terminal/*` output viewer with kill button.
- [ ] Build `ApprovalDrawer.tsx`:
  - Focus impacted nodes automatically on `GraphCanvas`.
  - Render syntax-highlighted unified diff via installed `shiki`, governing `DecisionRecord` constraints, and `<1 ms` `ty` diagnostics from `_meta`.
  - Render protocol `PermissionOption` buttons (`Allow Once`, `Allow Always`, `Reject`).
- [ ] Build `DecisionsTab.tsx` (search `.cbi/decisions.db`, history timeline, lock toggle, drift badges, jump-to-node) and `CheckpointsTab.tsx` (turn snapshots + 1-click Rewind).
- [ ] Run full end-to-end verification via `cbi cockpit` with a live `agy acp` session (live graph pulses, `outline` guardrail, approval drawer, checkpoint rewind).
- [ ] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- Reuse existing `src/ui/src/examples/`, `shiki`, `lucide-react`, and `src/ui/src/components/ui/` primitives — no extra UI dependencies.

## Verify
```bash
cd src/ui && npm run lint && npm run build
./venv/bin/pytest -v && ./venv/bin/ty check && ./venv/bin/ruff check src tests
```
