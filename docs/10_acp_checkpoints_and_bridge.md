# Milestone 10 — Turn Checkpoints, Watchdog Sync & FastAPI WebSocket Bridge

> **Mandatory**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before writing code and self-audit the diff against it before marking this milestone done (no copy-paste logic, dead code/wrappers, work before early-return guards, hardcoded magic values, missing single-line docstrings, or `# noqa`/`# type: ignore`).

## Goal
Add per-turn rollback checkpoints, bounded post-turn verification, `watchdog` live workspace syncing, and a standard ACP v1 WebSocket bridge for the UI.

## Files
- `src/core/acp/checkpoints.py`
- `src/core/acp/bridge.py`
- `src/core/cli.py`
- `tests/test_acp_bridge.py`

## Todo
- [ ] Implement `src/core/acp/checkpoints.py`:
  - Snapshot original contents of modified files plus `.cbi/decisions.db` `decision_history` cursor per `session/prompt` turn.
  - Implement 1-click rollback (`_cbi/checkpoint/list`, `_cbi/checkpoint/restore`) restoring files and re-syncing `.cbi/index.db`.
  - Add toggleable bounded post-turn verification (<=1 retry prompt if modified `.py` files leave `ty` errors or uncurated `warning`/`critical` drifts).
- [ ] Implement `src/core/acp/bridge.py` using FastAPI + `uvicorn` + `websockets`:
  - Expose `WS /acp` serializing/validating standard ACP frames with `acp.schema` models (`model_dump(by_alias=True, exclude_none=True)`), relaying `SessionAccumulator` snapshots alongside `_cbi/*` extensions (`_cbi/graph/snapshot`, `_cbi/graph/activity`, `_cbi/telemetry/update`, `_cbi/checkpoint/*`, `_cbi/policy/set`) since `acp.ws` in `1.1.0` is an empty placeholder.
  - Run `watchdog` observer on workspace `.py` edits outside `agy`, re-syncing `.cbi/index.db` and broadcasting live graph updates to connected UI clients.
  - Serve built `src/ui/dist/` static assets when present.
- [ ] Add `cbi cockpit` subcommand to `src/core/cli.py`.
- [ ] Add `tests/test_acp_bridge.py` covering WebSocket ACP roundtrip, checkpoint rollback, <=1 bounded retry, and `watchdog` graph update notifications.
- [ ] Self-audit diff against `~/.gemini/GEMINI.md` (shared helpers, zero dead code/wrappers, no magic values, single-line docstrings, zero suppressions).

## Guardrails
- Keep WebSocket transport strictly ACP v1 JSON-RPC 2.0 + `_cbi/*` extensions — do not invent a parallel REST API for session state.

## Verify
```bash
./venv/bin/pytest -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
