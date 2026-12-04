# Milestone 07 — Deterministic Self-Curating Decision Engine

## Goal
Store durable `DecisionRecord`s attached to code symbols with append-only history, `ast_hash` auto-reattach, `locked` protection, nearest-governing graph walks, and 3-tier drift reporting.

## Files
- `src/core/models.py`
- `src/core/storage/decisions.py`
- `src/core/storage/sync.py`
- `tests/test_decisions.py`

## Todo
- [ ] Add Decision Pydantic contracts (`DecisionRecord`, `DecisionHistoryEntry`, `DecisionDriftReport`, `DecisionOperation` with `ConfigDict(from_attributes=True)`) to `src/core/models.py`.
- [ ] Implement atomic `curate_decisions(operations, actor="agent")` in `src/core/storage/decisions.py`:
  - Support `create`, `update`, `supersede`, `reattach`, `confirm`, and `unlink`.
  - Enforce `locked` guard (block unauthorized mutations when `locked=True`).
  - Append an immutable `DecisionHistoryRow` snapshot before updating any decision.
- [ ] Hook auto-reattach and orphan safety into `src/core/storage/sync.py`:
  - Transition missing targets cleanly to `status="unlinked"` (never delete records).
  - Auto-reattach `unlinked` decisions when a moved or renamed symbol reappears with the exact same `ast_hash`.
- [ ] Implement `query_decisions(...)` (nearest-governing graph walk along lexical parents + graph edges + FTS5) and `preview_decision_impact(...)` (3-tier drift: body `ast_hash` change -> `info`, `signature_hash`/edge change -> `warning`, `unlinked` or `locked` violation -> `critical`), reading `[tool.cbi.decisions].escalate_to_dev` from `pyproject.toml`.
- [ ] Add `tests/test_decisions.py` verifying dual-DB survival, rename auto-reattach, non-destructive unlinking, `locked` guard, and 3-tier drift detection.

## Guardrails
- Deterministic graph and hash checks only — no speculative NLP, embedding, or fuzzy contradiction heuristics.

## Verify
```bash
./venv/bin/pytest tests/test_decisions.py -v
./venv/bin/ty check
./venv/bin/ruff check src tests
```
