# Codebase Indexer (`cbi`) — Master Milestone Checklist

Execute **one milestone at a time**, running its `## Verify` command before moving to the next.

> **Mandatory on every milestone**: Read `/Users/arnaud/.gemini/GEMINI.md` (`~/.gemini/GEMINI.md`) before starting and self-audit the diff against it before marking the milestone done.

## Phase 1 — Pure Core Engine & Stateless MCP
- [x] [01_setup_and_source.md](01_setup_and_source.md) — `pyproject.toml`, Phase 1 Pydantic models, UTF-8 `SourceDocument` & token locator
- [x] [02_pure_ast.md](02_pure_ast.md) — Pure static AST extractor (`ast.NodeVisitor`), rename-tolerant hashes, outline/slicer & external contracts
- [x] [03_pure_lsp.md](03_pure_lsp.md) — Pure Astral `ty server` JSON-RPC stdio client (UTF-8, virtual buffers, diagnostics, rename preview)
- [x] [04_indexer_and_cli.md](04_indexer_and_cli.md) — Thin two-pass `indexer.py`, `cbi` CLI (`argparse`), AST/LSP isolation boundary test
- [ ] [05_mcp_phase1.md](05_mcp_phase1.md) — FastMCP server (`core/mcp/server.py` + `tools.py`) exposing 3 stateless tools (`get_file_outline`, `read_symbol`, `inspect_lsp`)

## Phase 2 — Dual-SQLite ORM Storage & Decision Engine
- [ ] [06_storage_and_sync.md](06_storage_and_sync.md) — SQLAlchemy 2.x dual-SQLite ORM (`.cbi/index.db` + `.cbi/decisions.db`), FTS5, dirty sync, graph queries
- [ ] [07_decision_engine.md](07_decision_engine.md) — Decision curation, immutable history, `ast_hash` auto-reattach, `locked` guard, 3-tier drift
- [ ] [08_mcp_phase2.md](08_mcp_phase2.md) — Expand `core/mcp/` to all 8 tools (`search_symbols`, `query_code_graph`, decision tools, inline badges)

## Phase 3 — Official ACP v1 Controller & Cockpit Bridge
- [ ] [09_acp_session_and_guardrails.md](09_acp_session_and_guardrails.md) — `agent-client-protocol` SDK host for `agy acp`, read/write/permission gates, `terminal/*`
- [ ] [10_acp_checkpoints_and_bridge.md](10_acp_checkpoints_and_bridge.md) — Turn checkpoints, bounded post-turn check, `WS /acp` bridge, `watchdog` sync, `cbi cockpit`

## Phase 4 — React Agent Control Cockpit (`src/ui/`)
- [ ] [11_ui_acp_client_and_graph.md](11_ui_acp_client_and_graph.md) — WebSocket ACP JSON-RPC client, Cockpit layout shell, telemetry bar, live `@xyflow/react` graph
- [ ] [12_ui_console_and_controls.md](12_ui_console_and_controls.md) — Agent console, enriched approval drawer (`shiki`), Decisions & Checkpoints tabs, E2E verification

---

## Package Layout & Dependency DAG

```text
src/core/
├── models.py          # Pydantic v2 contracts (grown incrementally per phase)
├── source.py          # Shared UTF-8 SourceDocument, tokenize, ast.parse, symtable, token locator
├── ast/               # 100% pure static AST (zero core.lsp imports)
├── lsp/               # 100% pure ty JSON-RPC client (zero ast / core.ast imports)
├── indexer.py         # Thin two-pass composer (Pass 1 AST + Pass 2 ty LSP)
├── cli.py             # Minimal argparse CLI ("cbi")
├── storage/           # SQLAlchemy 2.x ORM + FTS5 + Decision engine
├── mcp/
│   ├── tools.py       # Plain MCP tool functions
│   └── server.py      # FastMCP registration & "cbi-mcp" entry point
└── acp/               # Official agent-client-protocol SDK host, interceptors & WS bridge
src/ui/                # React 19 + @xyflow/react Cockpit
```

**One-Way Dependencies**:
`models -> source -> ast` and `lsp` -> `indexer` -> `storage` -> `mcp` / `acp` -> `src/ui`

---

## Global Anti-Bloat Rules
- **Top-level imports only** (`ruff` rule `PLC0415`): never put imports inside functions, methods, or conditionals.
- **Zero silent `try / except ImportError` shims**, unused side-effect imports, `# noqa`, or `# type: ignore`.
- **Stdlib & official SDKs first**: use Python's `ast.NodeVisitor`, `ast.unparse`, `symtable`, `importlib.util.find_spec`, `difflib`, `argparse`, SQLAlchemy 2.x ORM, SQLite FTS5, and the `agent-client-protocol` Python SDK directly — never hand-write giant dispatch tables, hardcoded method dictionaries, or duplicate wrappers.
- **No speculative scope creep**: only add models, helpers, and abstractions directly needed by the milestone in front of you.
