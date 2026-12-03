# Phase 2 Spec — Dual-SQLite Graph Storage, Search & Self-Curating Architectural Decision Graph

## 1. Goal & Scope

Persist the deterministic Phase 1 code graph into fast local storage (`src/core/storage/`), build the **Self-Curating Architectural Decision Graph**, and upgrade `src/tools/server.py` to all **8 FastMCP tools**:
1. Codebase-wide indexed lookups (`search_symbols`, `query_code_graph`) with automatic incremental dirty-file sync.
2. Durable architectural memory (`DecisionRecord` + `decision_history`) that survives code rewrites, moves, and index rebuilds—and actively guards against stale architecture and contradicted design rules.

### Prerequisites & Non-Goals
- **Prerequisites**: Phase 1 ([01_phase1_engine_and_surgical_mcp.md](01_phase1_engine_and_surgical_mcp.md)) passing `./venv/bin/pytest`, `./venv/bin/ty check`, and `./venv/bin/ruff check src tests`.
- **Non-Goals**: ACP subprocess host and React Cockpit UI remain deferred to Phases 3 and 4.
- **SQLite Vector Extension Environment Note**: Pre-flight inspection showed the current macOS `./venv` Python 3.13 stdlib `sqlite3` build omits `Connection.enable_load_extension`. Because `sqlite-vec` (`0.1.9` installed in `./venv`) loads via SQLite extension loading, Phase 2 setup **must explicitly configure an extension-capable SQLite driver** (such as `pysqlite3` declared in `pyproject.toml`, or a Python runtime built with `--enable-loadable-sqlite-extensions`) rather than wrapping missing extension support in silent `try / except ImportError` shims.

---

## 2. Dual-SQLite Storage Architecture (`src/core/storage/`)

Splitting ephemeral code-index data from irreplaceable human/agent architectural decisions eliminates accidental data loss by design:

```text
.cbi/
├── index.db       # Disposable, rebuildable code graph (files, symbols, edges, FTS5)
└── decisions.db   # Durable architectural memory (decisions, decision_history, vec embeddings)
```

Opened together in SQLite via `ATTACH DATABASE '.cbi/decisions.db' AS decisions`:
- **`.cbi/index.db`** can be wiped or rebuilt anytime with zero loss of institutional knowledge.
- **`.cbi/decisions.db`** holds every `DecisionRecord`, constraint, rejected alternative, lock state, vector embedding, and full audit trail (`decision_history`).

### Incremental Dirty-File Auto-Sync
Before answering `search_symbols`, `query_code_graph`, `query_decisions`, or `preview_decision_impact`:
1. Check workspace `.py` files' `(mtime_ns, sha256)` against the `files` table in `.cbi/index.db`.
2. Re-extract only created, modified, or deleted files through Phase 1's `core.ast` + `core.lsp` pipeline inside a single transaction.
3. Result: queries immediately reflect `edit_file` changes without waiting for full-repo re-indexing or relying on a background file watcher alone.

---

## 3. Self-Curating Architectural Decision Graph (All 5 Design Branches)

Architectural decisions are attached directly to key structural `SymbolNode`s (`module`, `class`, `function`, `async_function`, `method`, `async_method`), stored strictly inside `.cbi/decisions.db` (zero extra markdown clutter checked into source folders).

```mermaid
flowchart TD
    EDIT["Agent plans or finishes code change"] --> PRE["preview_decision_impact<br/>(walks enclosing scopes + caller/callee graph)"]
    PRE --> CHK{"Critical drift, contradiction,<br/>rejected alternative revival,<br/>or locked decision?"}
    CHK -- "Yes (Fast Guardrail)" --> ESC["Interrupt & escalate to developer<br/>(ask/pause before proceeding)"]
    CHK -- "No (Routine info/warning)" --> CODE["Complete edits & run tests"]
    CODE --> BATCH["Batch pass at task end:<br/>curate_decisions"]
    BATCH --> HIST["Append to decision_history<br/>+ update decisions.db"]
```

### Branch 1 — 3-Layer Data-Loss Prevention
1. **Split Storage**: `.cbi/decisions.db` is physically separate from rebuildable `.cbi/index.db`.
2. **Non-Destructive Unlinking & Exact-`ast_hash` Auto-Reattach**:
   - Deleting, refactoring, or moving a function **never deletes** its `DecisionRecord`. Orphaned records simply transition to `status = "unlinked"`.
   - When a symbol reappears at a new path or name with the **exact same normalized `ast_hash`**, `core.storage` automatically reattaches the `DecisionRecord` to the new `qualname` and logs the move in history.
3. **Immutable Append-Only Audit Log (`decision_history`)**:
   - Every `create`, `update`, `supersede`, `reattach`, `confirm`, and `unlink` operation appends an immutable snapshot row (`timestamp`, `action`, `previous_payload_json`, `reason`, `evidence`, `actor`) before updating the active row.

### Branch 2 — Conflict & Contradiction Prevention
Each `DecisionRecord` stores:
- `id`, `target_qualname`, `target_ast_hash`, `target_graph_signature_hash`
- `title`, `rationale` (**why** this code/pattern exists)
- `architecture_notes` (**how** it integrates with neighbors and system conventions)
- `constraints` (explicit invariants to preserve)
- `rejected_alternatives` (approaches ruled out and why, so agents don't re-introduce failed designs)
- `status` (`active` | `superseded` | `unlinked`), `superseded_by`, `locked` (`bool`), `tags`, timestamps

Whenever code or decisions change, speculative graph + constraint evaluation checks touched symbols and connected neighbors against active `constraints` and `rejected_alternatives`—flagging contradictions before conflicting code lands.

### Branch 3 — 3-Tier Drift Detection & Developer Escalation
Whenever files re-index or pre-edit previews run, every affected `DecisionRecord` is classified into one of **3 drift tiers**:

| Drift Tier | Exact Trigger | Required Agent Behavior |
| :--- | :--- | :--- |
| **`info`** | Callable body `ast_hash` changed, while `graph_signature_hash` and architectural edges stayed identical. | Low friction: batch `confirm` or `update` at end of task if intent didn't change. |
| **`warning`** | `graph_signature_hash` changed (params, return type, `inherits`, `raises`, key outbound `calls`/`mutates`) **or** `sqlite-vec` semantic embedding drifted beyond threshold. | Agent must inspect the change against `rationale`/`constraints` and update, supersede, or confirm via `curate_decisions`. |
| **`critical`** | Target symbol went `unlinked`, change violates an active constraint or `rejected_alternatives`, or decision is `locked`. | Stops silent auto-updates; requires explicit conflict resolution or developer confirmation. |

**Configurable Escalation (`pyproject.toml`)**:
```toml
[tool.cbi.decisions]
escalate_to_dev = "critical"  # "critical" (default) | "warning" | "off"
```
Individual mission-critical records can also set `locked = true`, preventing any agent mutation or supersession without explicit developer approval.

### Branch 4 — Graph-Native Nearest Governing Decision Walk
Instead of brute-force regex rules or dumping every repo doc:
- Given one or more touched symbols, `core.storage` walks **up** enclosing lexical scopes (`method -> class -> module -> package`) and **across** architectural graph edges (`inherits`, `calls`, `mutates`, `raises`, `passes`) in `.cbi/index.db` to collect only the active decisions that actually govern the change.

### Branch 5 — Two-Speed Agent Guardrail Workflow
- **Speed 1 — Fast Path (Mid-Edit Guardrail)**: While coding, only pause/escalate mid-edit if `preview_decision_impact` triggers developer escalation (`critical`, active constraint / rejected-alternative contradiction, or `locked` decision).
- **Speed 2 — Batch Path (End-of-Task Curation)**: Routine new feature records (`create`), `warning` signature updates, and harmless `info` body confirmations are batched into a single `curate_decisions` call once implementation and tests settle.

---

## 4. Upgrading `src/tools/server.py` to All 8 MCP Tools

Phase 2 adds 5 tools to `src/tools/` (bringing total to **8**) and upgrades Phase 1's `get_file_outline` and `read_symbol`:

### Tool 4: `search_symbols(query=None, kind=None, module=None, inherits_from=None, returns_type=None, include_external=False, limit=25)`
- Fast FTS5 + SQL structured search over `.cbi/index.db` after incremental dirty-file sync.
- Excludes `kind="local"` and external `stdlib`/`site-packages` nodes by default (`include_external=False`).
- **Directly closes `ty 0.0.110` gaps**: Remember `ty` returned `null` for `typeHierarchy/subtypes` and unindexed `workspace/symbol`. Querying our persisted `inherits` and `returns` edges makes `inherits_from="BaseWorker"` and `returns_type="GraphExtractionResult"` 100% deterministic.

### Tool 5: `query_code_graph(target, direction="both", edge_kinds=None, depth=1, include_locals=False, limit=50)`
- Multi-hop traversal across all **11 `EdgeKind`s** (`imports`, `inherits`, `type`, `calls`, `passes`, `returns`, `raises`, `catches`, `reads`, `writes`, `mutates`).
- `include_locals=False` (default) gives clean symbol/module architecture; `include_locals=True` exposes `kind="local"` nodes for unbroken variable/mutation/crash traces inside functions.
- Always enforces `limit`, returns `total_count` + `has_more`, and emits concise 1-line edge previews instead of code dumps.

### Tool 6: `query_decisions(target=None, file_path=None, query=None, include_neighbors=True, include_unlinked=False, limit=20)`
- Uses the **Nearest Governing Decision Walk** (`target` or `file_path`) and/or **Hybrid Search** (SQLite FTS5 + `sqlite-vec` vector similarity on `query`) to surface *why* code is designed a certain way, existing API/route patterns, invariants, and rejected alternatives.

### Tool 7: `preview_decision_impact(files=None, symbols=None, unsaved_changes=None, proposed_curations=None)`
- Non-mutating dry run (works on disk edits, speculative `unsaved_changes`, or proposed decision edits).
- Computes expected drift tiers (`info` / `warning` / `critical`), detects `locked` decisions, checks `constraints` & `rejected_alternatives` across neighbors, and returns `requires_dev_escalation: bool`.

### Tool 8: `curate_decisions(operations, actor="agent")`
- Atomic batched transaction supporting `"create"`, `"update"`, `"supersede"`, `"reattach"`, `"confirm"`, and `"unlink"`.
- Refuses unauthorized changes to `locked=True` decisions unless explicitly unlocked/confirmed by the developer, flags contradictions with active neighbor rules/rejected alternatives, updates vector embeddings, and appends immutable `decision_history` rows.

### Phase 1 Tool Upgrades
- **`get_file_outline`** and **`read_symbol`** automatically append lightweight 1-line governing decision badges (e.g., `# [DECISION id=dec_04 locked=True] Split index.db vs decisions.db`) when `.cbi/index.db` + `.cbi/decisions.db` are present.

---

## 5. Planned Modules Under `src/core/storage/` & `src/tools/`

- `src/core/storage/schema.py` — SQLite DDL for `index.db` (files, symbols, edges, FTS5) and `decisions.db` (`decisions`, `decision_history`, `vec_decisions`), plus `ATTACH` connection management.
- `src/core/storage/sync.py` — Mtime + SHA-256 incremental workspace indexer feeding `index.db` and triggering `ast_hash` auto-reattach on moved/renamed symbols.
- `src/core/storage/graph_queries.py` — `search_symbols` + `query_code_graph` traversal & pagination.
- `src/core/storage/decisions.py` — Nearest Governing Decision Walk, 3-tier drift detector (`info`/`warning`/`critical`), contradiction/`locked` validator, hybrid FTS + `sqlite-vec` retrieval, and atomic `curate_decisions` executor.
- `src/tools/graph_tools.py` & `src/tools/decision_tools.py` — MCP bindings registered in `src/tools/server.py`.

---

## 6. Phase 2 Automated Verification

```bash
./venv/bin/pytest
./venv/bin/ty check
./venv/bin/ruff check src tests
```

### Required Test Suite Coverage (`tests/`)
1. **Dual-DB Resilience Test**: Populate `.cbi/index.db` + `.cbi/decisions.db`, delete `.cbi/index.db` completely, rebuild the index, and verify 100% of `DecisionRecord`s and `decision_history` survive intact and re-link.
2. **Rename / Move Auto-Reattach Test**: Move/rename a function (and rename an internal local variable inside it), re-sync, and verify its `DecisionRecord` automatically reattaches via `ast_hash` with a logged history entry.
3. **Orphan Safety Test**: Delete a documented symbol and assert its decision transitions cleanly to `status="unlinked"` instead of vanishing.
4. **3-Tier Drift, Contradiction & `locked` Guard Tests**: Verify body edit → `info`, signature/edge change → `warning`, `unlinked`/contradiction/rejected-alternative revival/`locked` → `critical` + blocked mutation.
5. **Dirty-File Sync & 8-Tool MCP Tests**: Edit a Python file on disk without manual CLI re-index and assert `search_symbols`, `query_code_graph`, `query_decisions`, `preview_decision_impact`, and `curate_decisions` immediately reflect the new graph and line spans.

---

## 7. Phase 2 Definition of Done

- [ ] `.cbi/index.db` and `.cbi/decisions.db` operate cleanly via `ATTACH` with `sqlite-vec` working explicitly without fallback shims.
- [ ] All 8 FastMCP tools in `src/tools/server.py` pass integration tests and obey context-budget pagination defaults.
- [ ] `./venv/bin/pytest`, `./venv/bin/ty check`, and `./venv/bin/ruff check src tests` all pass cleanly.
