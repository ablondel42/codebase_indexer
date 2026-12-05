"""Minimal command-line interface for indexing, outlining, and reading Python symbols."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from contextlib import nullcontext
from pathlib import Path

from core.ast import get_file_outline, slice_symbol
from core.indexer import FileIndexResult, index_file, index_workspace
from core.lsp import LspError, TyLspClient
from core.models import OutlineItem
from core.source import SourceDocument


def _add_common_flags(parser: argparse.ArgumentParser) -> None:
    """Attach shared `--workspace` and `--json` flags to a CLI subparser."""
    parser.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help="Workspace root directory used to compute module qualnames.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )


def _format_outline_items(items: Sequence[OutlineItem], indent: int = 0) -> list[str]:
    """Render nested `OutlineItem` nodes into indented human-readable lines."""
    lines: list[str] = []
    pad = "  " * indent
    for item in items:
        sig = f" — {item.signature}" if item.signature else ""
        lines.append(
            f"{pad}{item.kind.value} {item.name} (L{item.start_line}-L{item.end_line}){sig}"
        )
        if item.docstring:
            first_line = item.docstring.splitlines()[0]
            lines.append(f"{pad}  doc: {first_line}")
        if item.children:
            lines.extend(_format_outline_items(item.children, indent=indent + 1))
    return lines


def _serialize_index_results(results: Sequence[FileIndexResult]) -> list[dict[str, object]]:
    """Serialize `FileIndexResult` items into JSON-ready dictionaries."""
    return [
        {
            "file_path": res.file_path,
            "module_qualname": res.module_qualname,
            "sha256": res.sha256,
            "symbols": [sym.model_dump(mode="json") for sym in res.symbols],
            "edges": [edge.model_dump(mode="json") for edge in res.edges],
        }
        for res in results
    ]


def _optional_resolved(path: Path | None) -> Path | None:
    """Resolve an optional CLI path argument if supplied."""
    return path.resolve() if path is not None else None


def _run_index(args: argparse.Namespace) -> int:
    """Execute the `cbi index` subcommand."""
    target = args.path.resolve()
    if not target.exists():
        raise FileNotFoundError(target)
    workspace = _optional_resolved(args.workspace) or (
        target.parent if target.is_file() else target
    )
    context = TyLspClient(workspace, diagnostic_mode="off") if args.lsp else nullcontext(None)
    with context as client:
        results = (
            [index_file(target, workspace, lsp_client=client)]
            if target.is_file()
            else index_workspace(target, lsp_client=client)
        )
    if args.json:
        print(json.dumps(_serialize_index_results(results), indent=2))
        return 0

    total_symbols = 0
    total_edges = 0
    total_resolved = 0
    for res in results:
        sym_count = len(res.symbols)
        edge_count = len(res.edges)
        resolved_count = sum(1 for edge in res.edges if edge.resolved)
        total_symbols += sym_count
        total_edges += edge_count
        total_resolved += resolved_count
        print(
            f"{res.module_qualname}: {sym_count} symbols, "
            f"{edge_count} edges ({resolved_count} resolved)"
        )
    print(
        f"Total: {len(results)} files, {total_symbols} symbols, "
        f"{total_edges} edges ({total_resolved} resolved)"
    )
    return 0


def _run_outline(args: argparse.Namespace) -> int:
    """Execute the `cbi outline` subcommand."""
    outline = get_file_outline(
        SourceDocument.from_path(args.file),
        include_private=not args.no_private,
        include_docstrings=args.docstrings,
        workspace_root=_optional_resolved(args.workspace),
    )
    if args.json:
        print(outline.model_dump_json(indent=2))
        return 0

    print(f"{outline.module_qualname} ({outline.file_path}, {outline.line_count} lines)")
    for line in _format_outline_items(outline.items):
        print(line)
    return 0


def _run_read(args: argparse.Namespace) -> int:
    """Execute the `cbi read` subcommand."""
    sliced = slice_symbol(
        SourceDocument.from_path(args.file),
        args.symbol,
        include_context=not args.no_context,
        collapse_class_methods=not args.expand_methods,
        workspace_root=_optional_resolved(args.workspace),
    )
    if args.json:
        print(sliced.model_dump_json(indent=2))
        return 0

    print(f"# {sliced.qualname} ({sliced.kind.value}, L{sliced.start_line}-L{sliced.end_line})")
    if sliced.context_imports:
        print(f"# context imports: {', '.join(sliced.context_imports)}")
    if sliced.referenced_fields:
        print(f"# referenced fields: {', '.join(sliced.referenced_fields)}")
    print(sliced.source)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level `cbi` CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="cbi",
        description="Codebase Indexer CLI (two-pass AST + ty indexing, outlines, symbol slicing).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    index_parser = subparsers.add_parser("index", help="Index a Python file or workspace.")
    index_parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=Path("."),
        help="File or workspace directory to index (default: current directory).",
    )
    index_parser.add_argument(
        "--lsp",
        action="store_true",
        help="Run Pass 2 Astral ty LSP resolution in addition to static AST extraction.",
    )
    _add_common_flags(index_parser)
    index_parser.set_defaults(handler=_run_index)

    outline_parser = subparsers.add_parser("outline", help="Print a file's symbol outline.")
    outline_parser.add_argument("file", type=Path, help="Path to Python source file.")
    outline_parser.add_argument(
        "--no-private",
        action="store_true",
        help="Exclude private `_name` symbols from the outline.",
    )
    outline_parser.add_argument(
        "--docstrings",
        choices=("first_line", "full", "none"),
        default="first_line",
        help="How much docstring text to include per symbol.",
    )
    _add_common_flags(outline_parser)
    outline_parser.set_defaults(handler=_run_outline)

    read_parser = subparsers.add_parser("read", help="Read a numbered source slice for a symbol.")
    read_parser.add_argument("file", type=Path, help="Path to Python source file.")
    read_parser.add_argument("symbol", help="Qualname, dotted suffix, or unique symbol name.")
    read_parser.add_argument(
        "--no-context",
        action="store_true",
        help="Omit context imports and referenced fields.",
    )
    read_parser.add_argument(
        "--expand-methods",
        action="store_true",
        help="Show full method bodies when slicing a class instead of collapsing them.",
    )
    _add_common_flags(read_parser)
    read_parser.set_defaults(handler=_run_read)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, execute the selected subcommand, and return an exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (FileNotFoundError, LookupError, ValueError, LspError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
