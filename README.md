# Codebase Indexer (`cbi`)

Codebase Indexer maps Python projects into symbols and relationships, builds quick file outlines, and extracts focused slices of individual functions or classes. The goal is to help developers and AI coding tools read and reason about code without loading entire files.

**Current status:** Early development (4 of 12 milestones complete). The Python analyzer, optional Astral `ty` language-server integration, and `cbi` CLI work today. The MCP server, SQLite storage, decision tracking, agent controller, and web UI are planned next.

## What Works Today

- **Static Python parsing (`src/core/source.py`, `src/core/ast/`)**: Finds Python files, extracts modules, classes, methods, functions, and fields, records relationships (calls, imports, inheritance, type annotations, and mutations), and computes structural hashes that stay stable even when local variables are renamed.
- **File outlines & symbol reading (`src/core/ast/slicer.py`)**: Generates compact file outlines, slices a single symbol together with its needed imports and referenced fields, and inspects external library signatures and `.pyi` stubs.
- **Type-aware resolution (`src/core/lsp/client.py`)**: Connects to Astral's `ty server` over JSON-RPC to resolve cross-file definitions, hover details, type definitions, diagnostics, rename previews, and unsaved in-memory edits.
- **Two-pass indexer & CLI (`src/core/indexer.py`, `src/core/cli.py`)**: Combines fast syntax-only indexing (Pass 1) with optional `--lsp` resolution (Pass 2), exposed through the `cbi` command.

## Setup

Requires Python 3.11+ (developed and type-checked on Python 3.13). Installing dev dependencies includes Astral `ty`, which is needed for `--lsp` mode.

```bash
python3 -m venv venv
./venv/bin/pip install -e ".[dev]"
```

## CLI Usage

```bash
# Index the current directory (syntax only, or add --lsp for type-aware resolution)
./venv/bin/cbi index .
./venv/bin/cbi index . --lsp

# Print a file's outline (also supports --no-private, --docstrings first_line|full|none, --json)
./venv/bin/cbi outline src/core/indexer.py

# Read a single symbol with its relevant imports and fields
# (also supports --no-context, --expand-methods, --workspace <dir>, --json)
./venv/bin/cbi read src/core/indexer.py index_file
```

All subcommands also accept `--workspace <dir>` and `--json`.

## Project Layout

```text
src/
├── core/
│   ├── models.py     # Shared Pydantic data models
│   ├── source.py     # UTF-8 file loading, tokenization, AST/symtable helpers
│   ├── ast/          # Pure static Python analysis, hashing, outlines, slicing
│   ├── lsp/          # Pure Astral ty JSON-RPC client
│   ├── indexer.py    # Two-pass indexer combining AST (Pass 1) and ty LSP (Pass 2)
│   ├── cli.py        # argparse CLI ("cbi")
│   ├── mcp/          # Placeholder for the MCP server (Milestone 5)
│   ├── storage/      # Placeholder for SQLite index & decisions (Milestones 6-7)
│   └── acp/          # Placeholder for the agent controller (Milestones 9-10)
└── ui/               # Vite + React + Tailwind + React Flow starter scaffold (Milestones 11-12)
tests/                # Pytest suite and architecture boundary tests
docs/                 # Milestone checklists and specs
```

Static parsing (`core.ast`) and language-server I/O (`core.lsp`) stay completely separate and never import each other—`core.indexer` brings them together.

## Roadmap

See [docs/00_todo.md](docs/00_todo.md) for the full milestone checklist:

- **Phase 1 — Core Engine & Stateless MCP**: Core engine and `cbi` CLI are complete (Milestones 1–4). Next up is the `cbi-mcp` server (Milestone 5; `cbi-mcp` is declared in `pyproject.toml` but not yet implemented).
- **Phase 2 — Storage & Decisions**: Dual-SQLite index, full-text search, architectural decision tracking, and expanded MCP tools (Milestones 6–8).
- **Phase 3 — Agent Controller (ACP)**: Session guardrails, turn checkpoints, and live WebSocket bridge (Milestones 9–10).
- **Phase 4 — Web Cockpit (`src/ui/`)**: Interactive code graph, approval drawer, and decision/checkpoint views (Milestones 11–12).

## Development Checks

```bash
./venv/bin/pytest
./venv/bin/ruff check src tests
./venv/bin/ty check
```
