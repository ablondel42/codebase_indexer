# Codebase Indexer (`cbi`) — Architecture Overview & Phase Roadmap

Welcome to the specification suite for rebuilding `codebase-indexer` (`cbi`) cleanly from the ground up.

Rather than mixing partial AST parsing with regex guesses and dumping huge files into an AI agent's context window, `cbi` combines five deterministic layers into a single platform:

1. **Python Compiler Frontend & Complete Grammar (`core.source`, `core.ast`)** — Uses Python's own `tokenize`, `ast`, `symtable`, `builtins`, and `sys.stdlib_module_names` to parse and trace every construct in Python 3.13 without silent skips.
2. **Astral Rust Type & Target Engine (`core.lsp`)** — Drives Astral's `ty` language server over native UTF-8 byte offsets for sub-millisecond type, MRO, `.pyi` stub, and virtual-environment (`site-packages`) resolution.
3. **Dual-SQLite Graph & Self-Curating Decision Memory (`core.storage`)** — Persists a rebuildable code graph (`.cbi/index.db`) alongside a durable, append-only Architectural Decision Graph (`.cbi/decisions.db`) so coding agents understand *why* code is shaped the way it is and automatically follow existing patterns.
4. **Surgical 8-Tool FastMCP Interface (`tools`)** — Lets agents request collapsed file outlines, exact symbol slices with smart local context, live `ty` checks, multi-hop graph traces, and governing decisions instead of wasting context tokens on 800-line file reads.
5. **Official ACP v1 Control Cockpit (`core.acp` + `src/ui/`)** — Speaks the official JSON-RPC 2.0 **Agent Client Protocol (`protocolVersion: 1`)** over stdio to **Antigravity (`agy acp`)** and over WebSocket to a React Cockpit UI, giving you live graph visibility, read/write guardrails, enriched approval cards, per-turn checkpoints, and tool-effectiveness telemetry.

> [!NOTE]
> **How to use `/docs`**: Each numbered spec below is written to be self-contained and executed sequentially (`01` → `02` → `03` → `04`), stopping cleanly between phases for verification and review.

---

## End-to-End Architecture Diagram

```mermaid
flowchart LR
    UI["Phase 4: Agent Cockpit UI<br/>src/ui/ (React 19 + @xyflow/react)"] <-->|"WebSocket: ACP v1 JSON-RPC 2.0<br/>(+ _meta & _cbi/* extensions)"| BRIDGE["Phase 3: FastAPI WebSocket Bridge<br/>& Guardrail Interceptors (core.acp)"]
    BRIDGE <-->|"stdio NDJSON: ACP v1<br/>(initialize · session/* · fs/* · terminal/*)"| AGY["Antigravity Agent<br/>(agy acp v1.5.14)"]
    AGY <-->|"stdio / mcpServers auto-injected"| MCP["Phase 1 & 2: FastMCP Server<br/>src/tools/ (tools.server · 8 tools)"]

    SRC["Phase 1: Shared Frontend<br/>core.source (tokenize + ast + symtable)"] --> AST["Phase 1: Grammar & Flow Walker<br/>core.ast (all 67 ASDL constructs)"]
    SRC --> TY["Phase 1: Type & Target Resolver<br/>core.lsp (Astral ty, UTF-8)"]
    AST --> MERGE["Phase 1: Deterministic Graph Builder<br/>14 SymbolKinds · 11 EdgeKinds"]
    TY --> MERGE
    AST --> MCP
    TY --> MCP
    MERGE --> IDX["Phase 2: .cbi/index.db<br/>(core.storage disposable code graph)"]
    DEC["Phase 2: .cbi/decisions.db<br/>(durable DecisionRecords + history)"] <--> IDX
    IDX --> MCP
    DEC --> MCP
    IDX --> BRIDGE
    DEC --> BRIDGE
    TY --> BRIDGE
```

---

## Verified Repository & Package Layout

The source tree is organized into three top-level areas under `src/`, eliminating naming collisions with Python's standard library (`ast`, `tokenize`, `types`) or installed PyPI packages (`mcp`, `fastmcp`, `pydantic`, `sqlite-vec`, `ty`):

```text
codebase_indexer/
├── pyproject.toml              # Build config, dependencies, [tool.ty], [tool.ruff], [tool.cbi.decisions]
├── docs/                       # Ordered phase specifications (00 through 04)
├── src/
│   ├── core/                   # Top-level Python engine package ("import core")
│   │   ├── models.py           # Shared Pydantic contracts (Symbols, Edges, MCP, Decisions)
│   │   ├── source.py           # Shared tokenize + ast + symtable + UTF-8 offset frontend
│   │   ├── cli.py              # "cbi" CLI entry point
│   │   ├── ast/                # Phase 1: Complete 3.13 ASDL visitor, hashes, dunders, 5-layer mutates
│   │   ├── lsp/                # Phase 1: Managed Astral ty server client & .pyi stub rules
│   │   ├── storage/            # Phase 2: Dual-SQLite (.cbi/index.db + decisions.db) & Decision engine
│   │   └── acp/                # Phase 3: Official ACP v1 (203 schemas), agy host, interceptors & WS bridge
│   ├── tools/                  # Top-level FastMCP server package ("import tools", CLI: "cbi-mcp")
│   └── ui/                     # Phase 4: Vite + React 19 + @xyflow/react Agent Control Cockpit
└── tests/                      # Mirrors phases cleanly; isolated duplicate fixtures live under tests/fixtures/
```

**Verified locally**: With `src/` on `sys.path` via editable install, `import core` resolves directly to `src/core/__init__.py` without custom `PYTHONPATH`, standard-library `ast` stays unshadowed alongside `core.ast`, and `tools` resolves cleanly alongside PyPI's `mcp` and `fastmcp` packages (`fastmcp 4.2.1` / `mcp 2.3.0`).

---

## Global Engineering Guardrails (Apply to Every Phase)

Every line of Python written across Phases 1–3 **must** adhere to these repository-wide engineering rules:

1. **Top-Level Imports Only (`ruff` `PLC0415`)**: Always place `import` and `from ... import ...` at the top of the module. Never place imports inside functions, methods, or conditionals to hide circular dependencies—fix circular references by keeping module boundaries clean (`models` → `source` → `lsp`/`ast` → `storage` → `acp`).
2. **Zero Silent `try / except ImportError` Blocks or Shims**: Never wrap imports in `try / except ImportError: pass`, fallback stubs, or dual-version compatibility shims. Import declared packages directly (e.g. `from fastmcp import FastMCP`) and keep `pyproject.toml` aligned with `./venv`.
3. **No Unused Side-Effect Imports**: Never add unused imports suppressed with `# noqa: F401`.
4. **Surface Missing Runtime Capabilities Explicitly**: If an environment lacks a required binary or SQLite extension capability, raise a clear, actionable setup error rather than hiding failures behind runtime fallbacks.
5. **Deterministic Binary Discovery**:
   - Resolve `ty` from the active Python environment first (`Path(sys.executable).resolve().with_name("ty")`), falling back to `shutil.which("ty")`—never hardcode relative `./venv/bin/ty` (which breaks if a subprocess `cwd` differs from repo root).
   - Resolve `agy` via `shutil.which("agy")` (or configured path) cleanly.

---

## Summary of All 11 Architectural Decisions

| # | Decision | Practical Meaning | Primary Spec |
| :-: | :--- | :--- | :--- |
| **1** | **One Shared Frontend (`core.source`)** | Single `tokenize` + `ast` + `symtable` + UTF-8 byte table used by `ast`, `lsp`, and `tools`. | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **2** | **14 `SymbolKind`s (with `"local"`)** | Function locals kept as `kind="local"` (`ast_hash=None`) for unbroken crash/mutation traces; hidden from default search/UI. | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **3** | **Canonical External & `builtins` Indexing** | Resolve stdlib, `venv`, typeshed `.pyi`, and `builtins` targets cleanly (`builtins.ValueError`, `pydantic.main.BaseModel`). | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **4** | **Dual Constructor Wiring (`Cls(...)`)** | Record `"calls"` to *both* the class AND resolved MRO `__new__`/`__init__`, plus `"passes"` to parameters/fields. | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **5** | **Implicit Data Model Protocols (Level A)** | Resolve implicit `__enter__`/`__exit__`, `__iter__`/`__next__`, `__or__`/`__call__`/descriptors on repo + libs (skip builtin math noise). | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **6** | **5-Layer `"mutates"` + Alias Tracing** | Detect direct writes, `AugAssign`, local aliases, getter aliases, and `.pyi`/call-propagated mutations. | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **7** | **Clean 11 `EdgeKind` Vocabulary** | `imports`, `inherits`, `type`, `calls`, `passes`, `returns`, `raises`, `catches`, `reads`, `writes`, `mutates`. | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **8** | **Rename-Tolerant `ast_hash` + `graph_signature_hash`** | `$p0`/`$l0` normalized AST hash + external interface contract hash (body refactor vs API change). | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **9** | **100% Python 3.13 ASDL Coverage** | Explicit handlers for all 28 `stmt`, 27 `expr`, 8 `pattern`, 3 `type_param`, 1 `excepthandler` nodes + runtime test. | [Phase 1](01_phase1_engine_and_surgical_mcp.md) |
| **10** | **8-Tool Unified Surgical FastMCP (`src/tools/`)** | 3 stateless AST/`ty` tools in Phase 1 + 2 SQLite graph tools + 3 Decision tools in Phase 2. | [Phase 1](01_phase1_engine_and_surgical_mcp.md) & [Phase 2](02_phase2_storage_graph_and_decisions.md) |
| **11** | **Official ACP v1 Cockpit (`core.acp` + `src/ui/`)** | All 203 official ACP v1 schema types controlling `agy acp`, guardrails, 1-click checkpoints & React `@xyflow/react` Cockpit. | [Phase 3](03_phase3_acp_v1_controller.md) & [Phase 4](04_phase4_cockpit_ui.md) |

---

## Ordered Execution Index

Execute these specifications strictly in order:

1. **[01_phase1_engine_and_surgical_mcp.md](01_phase1_engine_and_surgical_mcp.md)** — Core compiler engine (`src/core/{models,source,ast,lsp}`) + Phase 1 stateless FastMCP surgical reading/LSP tools (`src/tools/`).
2. **[02_phase2_storage_graph_and_decisions.md](02_phase2_storage_graph_and_decisions.md)** — Dual-SQLite persistence (`.cbi/index.db` + `.cbi/decisions.db`), dirty-file sync, Self-Curating Architectural Decision Engine, and full 8-tool MCP upgrade.
3. **[03_phase3_acp_v1_controller.md](03_phase3_acp_v1_controller.md)** — Official ACP v1 JSON-RPC 2.0 protocol (all 203 types), `agy acp` subprocess controller, surgical/permission/terminal interceptors, turn checkpoints, and FastAPI WebSocket bridge.
4. **[04_phase4_cockpit_ui.md](04_phase4_cockpit_ui.md)** — Interactive React 19 + `@xyflow/react` Control Cockpit wired end-to-end to the Phase 3 WebSocket ACP bridge.
