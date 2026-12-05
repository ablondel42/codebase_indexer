"""Two-pass codebase indexer composing static AST extraction with Astral ty LSP."""

from __future__ import annotations

import site
import sys
import sysconfig
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.ast import ExtractionResult, extract_file, symbol_at_line
from core.lsp import LspError, TyLspClient
from core.models import Edge, EdgeKind, ReferenceSite, SymbolKind, SymbolNode
from core.source import EXCLUDED_DIRS, PYTHON_SUFFIXES, SourceDocument, discover_python_files

_EXTERNAL_PACKAGE_DIRS: frozenset[str] = frozenset({"site-packages", "dist-packages"})
_NON_WORKSPACE_DIRS: frozenset[str] = EXCLUDED_DIRS | _EXTERNAL_PACKAGE_DIRS
_STDLIB_DIR_NAME = "stdlib"
_TYPESHED_PKG_NAME = "_typeshed"
_STUB_PACKAGE_SUFFIX = "-stubs"


@dataclass(frozen=True)
class FileIndexResult:
    """Indexed symbols, resolved/unresolved edges, and reference sites for one file."""

    file_path: str
    module_qualname: str
    sha256: str
    symbols: list[SymbolNode]
    edges: list[Edge]
    references: list[ReferenceSite]


def _python_env_roots() -> tuple[Path, ...]:
    """Collect active environment package and stdlib roots sorted longest-first."""
    candidates: list[str] = []
    for key in ("purelib", "platlib", "stdlib", "platstdlib"):
        value = sysconfig.get_path(key)
        if value:
            candidates.append(value)
    candidates.extend(site.getsitepackages())
    user_site = site.getusersitepackages()
    if user_site:
        candidates.append(user_site)
    candidates.extend(entry for entry in sys.path if entry and entry != ".")

    seen: set[Path] = set()
    roots: list[Path] = []
    for raw in candidates:
        path = Path(raw).resolve()
        if path in seen or not path.is_dir():
            continue
        seen.add(path)
        roots.append(path)
    roots.sort(key=lambda p: (len(p.parts), len(str(p))), reverse=True)
    return tuple(roots)


def _resolve_module_root(
    target_path: Path,
    workspace_root: Path,
    env_roots: tuple[Path, ...],
) -> Path | None:
    """Determine the module-root directory for `target_path` when computing qualnames."""
    if target_path.is_relative_to(workspace_root):
        rel_parts = target_path.relative_to(workspace_root).parts
        if _NON_WORKSPACE_DIRS.isdisjoint(rel_parts):
            return workspace_root
    for root in env_roots:
        if target_path.is_relative_to(root):
            return root
    for parent in target_path.parents:
        if parent.name in _EXTERNAL_PACKAGE_DIRS:
            return parent
        if parent.name == _STDLIB_DIR_NAME:
            rel = target_path.relative_to(parent)
            top_name = Path(rel.parts[0]).stem
            if top_name in sys.stdlib_module_names or top_name == _TYPESHED_PKG_NAME:
                return parent
    if target_path.stem == "__init__":
        return target_path.parent.parent
    return None


def _normalize_stub_qualname(qualname: str) -> str:
    """Strip PEP 561 `-stubs` suffix from the top package segment if present."""
    head, sep, tail = qualname.partition(".")
    if head.endswith(_STUB_PACKAGE_SUFFIX) and len(head) > len(_STUB_PACKAGE_SUFFIX):
        head = head.removesuffix(_STUB_PACKAGE_SUFFIX)
        return f"{head}{sep}{tail}"
    return qualname


def _location_matches_symbol(
    doc: SourceDocument,
    start_line: int,
    end_line: int,
    start_col: int,
    end_col: int,
    sym: SymbolNode,
) -> bool:
    """Verify an LSP location range identifies `sym` rather than a same-body local name."""
    if sym.kind is SymbolKind.MODULE:
        return True
    if start_line == end_line and end_col > start_col and 1 <= start_line <= len(doc.lines):
        span = (
            doc.lines[start_line - 1]
            .encode("utf-8")[start_col:end_col]
            .decode("utf-8", errors="ignore")
            .strip()
        )
        leaf = span.rsplit(".", 1)[-1]
        if leaf:
            return leaf == sym.name
    return start_line == sym.start_line


def _load_target(
    target_path: Path | str,
    workspace_root: Path,
    env_roots: tuple[Path, ...],
    target_cache: dict[Path, tuple[SourceDocument, ExtractionResult] | None],
) -> tuple[SourceDocument, ExtractionResult] | None:
    """Load and statically extract a target `.py`/`.pyi` file, caching per resolved path."""
    resolved = Path(target_path).resolve()
    if resolved in target_cache:
        return target_cache[resolved]
    if resolved.suffix not in PYTHON_SUFFIXES or not resolved.is_file():
        target_cache[resolved] = None
        return None
    mod_root = _resolve_module_root(resolved, workspace_root, env_roots)
    try:
        doc = SourceDocument.from_path(resolved)
        extracted = extract_file(doc, workspace_root=mod_root, compute_hashes=False)
    except (OSError, SyntaxError, UnicodeDecodeError):
        target_cache[resolved] = None
        return None
    entry = (doc, extracted)
    target_cache[resolved] = entry
    return entry


def _resolve_location_qualname(
    loc: dict[str, Any],
    workspace_root: Path,
    env_roots: tuple[Path, ...],
    target_cache: dict[Path, tuple[SourceDocument, ExtractionResult] | None],
) -> str | None:
    """Map a normalized LSP location dict back to a canonical symbol qualname."""
    loaded = _load_target(loc["file_path"], workspace_root, env_roots, target_cache)
    if loaded is None:
        return None
    doc, extracted = loaded
    start_line = int(loc["start_line"])
    start_col = int(loc["start_col"])
    end_line = int(loc["end_line"])
    end_col = int(loc["end_col"])
    if start_line == 1 and start_col == 0 and end_line == 1 and end_col == 0:
        return _normalize_stub_qualname(extracted.module_qualname)
    col_hint = max(start_col, end_col - 1) if end_line == start_line else start_col
    sym = symbol_at_line(extracted, start_line, col=col_hint)
    if sym is None:
        return None
    if not _location_matches_symbol(doc, start_line, end_line, start_col, end_col, sym):
        return None
    return _normalize_stub_qualname(sym.qualname)


def _resolve_locations(
    locations: list[dict[str, Any]],
    workspace_root: Path,
    env_roots: tuple[Path, ...],
    target_cache: dict[Path, tuple[SourceDocument, ExtractionResult] | None],
) -> list[str]:
    """Resolve and order-deduplicate canonical symbol qualnames for LSP locations."""
    resolved: dict[str, None] = {}
    for loc in locations:
        qualname = _resolve_location_qualname(loc, workspace_root, env_roots, target_cache)
        if qualname is not None:
            resolved[qualname] = None
    return list(resolved)


def _resolve_file_edges(
    doc: SourceDocument,
    extracted: ExtractionResult,
    workspace_root: Path,
    lsp_client: TyLspClient,
    env_roots: tuple[Path, ...],
    target_cache: dict[Path, tuple[SourceDocument, ExtractionResult] | None],
) -> list[Edge]:
    """Run Pass 2 ty resolution on `extracted.references` and merge into edges."""
    lsp_client.open_document(doc.path, doc.text)
    def_cache: dict[tuple[int, int], list[str]] = {}
    tdef_cache: dict[tuple[int, int], list[str]] = {}

    def _query_qualnames(
        cache: dict[tuple[int, int], list[str]],
        query_fn: Callable[[Path, int, int], list[dict[str, Any]]],
        pos: tuple[int, int],
    ) -> list[str]:
        """Query `ty` once per `(line, col)` coordinate and resolve target qualnames."""
        if pos in cache:
            return cache[pos]
        try:
            locs = query_fn(doc.path, pos[0], pos[1])
        except LspError:
            cache[pos] = []
            return []
        targets = _resolve_locations(locs, workspace_root, env_roots, target_cache)
        cache[pos] = targets
        return targets

    resolved_targets: dict[tuple[str, EdgeKind, int, int], list[str]] = {}
    for ref in extracted.references:
        pos = (ref.line, ref.col)
        targets = _query_qualnames(def_cache, lsp_client.definition, pos)
        if not targets and ref.edge_hint is not EdgeKind.MUTATES:
            targets = _query_qualnames(tdef_cache, lsp_client.type_definition, pos)
        if targets:
            resolved_targets[(ref.source_qualname, ref.edge_hint, ref.line, ref.col)] = targets

    merged_edges: list[Edge] = []
    for edge in extracted.edges:
        targets = resolved_targets.get((edge.source_qualname, edge.kind, edge.line, edge.col))
        if not targets:
            merged_edges.append(edge)
            continue
        for target in targets:
            merged_edges.append(
                edge.model_copy(update={"target_qualname": target, "resolved": True})
            )
    return merged_edges


def _extract_document(path: Path, workspace_root: Path) -> tuple[SourceDocument, ExtractionResult]:
    """Read a Python file and run Pass 1 static AST extraction."""
    doc = SourceDocument.from_path(path)
    return (doc, extract_file(doc, workspace_root=workspace_root))


def _build_result(
    doc: SourceDocument,
    extracted: ExtractionResult,
    edges: list[Edge],
) -> FileIndexResult:
    """Assemble a `FileIndexResult` from extracted Pass 1/Pass 2 artifacts."""
    return FileIndexResult(
        file_path=str(doc.path),
        module_qualname=extracted.module_qualname,
        sha256=doc.sha256,
        symbols=extracted.symbols,
        edges=edges,
        references=extracted.references,
    )


def index_file(
    path: Path | str,
    workspace_root: Path | str,
    lsp_client: TyLspClient | None = None,
) -> FileIndexResult:
    """Index one Python file via Pass 1 AST extraction and optional Pass 2 ty resolution."""
    resolved_path = Path(path).resolve()
    resolved_root = Path(workspace_root).resolve()
    doc, extracted = _extract_document(resolved_path, resolved_root)
    if lsp_client is None:
        return _build_result(doc, extracted, extracted.edges)

    target_cache: dict[Path, tuple[SourceDocument, ExtractionResult] | None] = {
        resolved_path: (doc, extracted)
    }
    edges = _resolve_file_edges(
        doc,
        extracted,
        resolved_root,
        lsp_client,
        _python_env_roots(),
        target_cache,
    )
    return _build_result(doc, extracted, edges)


def index_workspace(
    workspace_root: Path | str,
    lsp_client: TyLspClient | None = None,
) -> list[FileIndexResult]:
    """Index all discovered Python files under `workspace_root` using Pass 1 and optional Pass 2."""
    resolved_root = Path(workspace_root).resolve()
    files = discover_python_files(resolved_root)
    parsed_files: list[tuple[SourceDocument, ExtractionResult]] = []
    target_cache: dict[Path, tuple[SourceDocument, ExtractionResult] | None] = {}
    for file_path in files:
        doc, extracted = _extract_document(file_path, resolved_root)
        parsed_files.append((doc, extracted))
        target_cache[doc.path] = (doc, extracted)

    if lsp_client is None:
        return [_build_result(doc, extracted, extracted.edges) for doc, extracted in parsed_files]

    env_roots = _python_env_roots()
    return [
        _build_result(
            doc,
            extracted,
            _resolve_file_edges(
                doc, extracted, resolved_root, lsp_client, env_roots, target_cache
            ),
        )
        for doc, extracted in parsed_files
    ]
