"""File outlines, line-numbered symbol slicing, and external `.py`/`.pyi` contracts."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
from typing import Literal

from core.ast.extractor import (
    ExtractionResult,
    expr_target_coord,
    extract_file,
    is_self_attr,
    iter_assign_targets,
    node_start_line,
)
from core.ast.hashing import format_signature
from core.models import (
    ExternalContract,
    FileOutline,
    OutlineItem,
    SymbolKind,
    SymbolNode,
    SymbolSlice,
)
from core.source import (
    PYTHON_SUFFIXES,
    ParsedSource,
    SourceDocument,
    ensure_parsed,
    parse_source,
)

_DEF_NODES = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _is_private(name: str) -> bool:
    """Return True for single-underscore private or name-mangled names (keeping dunders)."""
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _format_docstring(
    doc: str | None,
    mode: Literal["first_line", "full", "none"],
) -> str | None:
    """Format an optional docstring according to the outline detail mode."""
    if doc is None or mode == "none":
        return None
    if mode == "full":
        return doc
    lines = doc.strip().splitlines()
    return lines[0].strip() if lines else None


def get_file_outline(
    source: SourceDocument | ParsedSource,
    *,
    include_private: bool = True,
    include_docstrings: Literal["first_line", "full", "none"] = "first_line",
    workspace_root: Path | None = None,
) -> FileOutline:
    """Build a nested symbol outline for `source` without starting an LSP server."""
    parsed = ensure_parsed(source)
    extracted = extract_file(parsed, workspace_root=workspace_root)
    top_items: list[OutlineItem] = []
    by_qualname: dict[str, OutlineItem] = {}

    for sym in extracted.symbols:
        if sym.kind is SymbolKind.MODULE:
            continue
        if not include_private and _is_private(sym.name):
            continue
        item = OutlineItem(
            qualname=sym.qualname,
            name=sym.name,
            kind=sym.kind,
            start_line=sym.start_line,
            end_line=sym.end_line,
            signature=sym.signature,
            docstring=_format_docstring(sym.docstring, include_docstrings),
            ast_hash=sym.ast_hash,
        )
        if sym.parent_qualname == extracted.module_qualname:
            top_items.append(item)
            by_qualname[sym.qualname] = item
        elif sym.parent_qualname is not None and sym.parent_qualname in by_qualname:
            by_qualname[sym.parent_qualname].children.append(item)
            by_qualname[sym.qualname] = item

    return FileOutline(
        file_path=str(parsed.document.path),
        module_qualname=extracted.module_qualname,
        line_count=len(parsed.document.lines),
        items=top_items,
    )


def _resolve_target_symbol(symbols: list[SymbolNode], target: str) -> SymbolNode:
    """Resolve `target` by exact qualname, dotted suffix, or unique short symbol name."""
    non_module = [sym for sym in symbols if sym.kind is not SymbolKind.MODULE]
    for sym in symbols:
        if sym.qualname == target:
            return sym

    suffix_matches = [sym for sym in non_module if sym.qualname.endswith(f".{target}")]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    if len(suffix_matches) > 1:
        names = [sym.qualname for sym in suffix_matches]
        raise ValueError(f"Ambiguous symbol target {target!r}: {names}")

    name_matches = [sym for sym in non_module if sym.name == target]
    if len(name_matches) == 1:
        return name_matches[0]
    if len(name_matches) > 1:
        names = [sym.qualname for sym in name_matches]
        raise ValueError(f"Ambiguous symbol target {target!r}: {names}")

    raise LookupError(f"Symbol {target!r} not found")


def _matches_value_symbol(node: ast.Assign | ast.AnnAssign, sym: SymbolNode) -> bool:
    """Return True when `node` binds `sym` at its exact extracted coordinate."""
    raw_targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    for raw_target in raw_targets:
        for target in iter_assign_targets(raw_target):
            if (
                isinstance(target, ast.Name)
                and target.id == sym.name
                and node.lineno == sym.start_line
                and target.col_offset == sym.start_col
            ):
                return True
            if (
                is_self_attr(target)
                and target.attr == sym.name
                and expr_target_coord(target)[1:] == (sym.start_line, sym.start_col)
            ):
                return True
    return False


def _find_ast_node(tree: ast.Module, sym: SymbolNode) -> ast.AST:
    """Locate the AST node corresponding to an extracted `SymbolNode`."""
    if sym.kind is SymbolKind.MODULE:
        return tree
    for node in ast.walk(tree):
        if (
            isinstance(node, _DEF_NODES)
            and node_start_line(node) == sym.start_line
            and node.name == sym.name
            and node.col_offset == sym.start_col
        ):
            return node
        if (
            sym.kind in (SymbolKind.FIELD, SymbolKind.VARIABLE)
            and isinstance(node, (ast.Assign, ast.AnnAssign))
            and _matches_value_symbol(node, sym)
        ):
            return node
    raise LookupError(f"AST node for symbol {sym.qualname!r} not found")


def _format_alias(alias: ast.alias) -> str:
    """Format an `ast.alias` into canonical source syntax."""
    return f"{alias.name} as {alias.asname}" if alias.asname else alias.name


def _collect_context_imports(tree: ast.Module, node: ast.AST) -> list[str]:
    """Return top-level import lines whose bound names are referenced within `node`."""
    if node is tree:
        return []
    used_names = {child.id for child in ast.walk(node) if isinstance(child, ast.Name)}
    if not used_names:
        return []

    imports: list[str] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            matched = [
                _format_alias(alias)
                for alias in stmt.names
                if (alias.asname or alias.name.split(".", 1)[0]) in used_names
            ]
            if matched:
                imports.append(f"import {', '.join(matched)}")
        elif isinstance(stmt, ast.ImportFrom):
            matched = [
                _format_alias(alias)
                for alias in stmt.names
                if (alias.asname or alias.name) in used_names
            ]
            if matched:
                prefix = f"{'.' * stmt.level}{stmt.module or ''}"
                imports.append(f"from {prefix} import {', '.join(matched)}")
    return imports


def _render_numbered_slice(
    doc: SourceDocument,
    sym: SymbolNode,
    ast_node: ast.AST,
    *,
    collapse_class_methods: bool,
) -> tuple[str, list[str]]:
    """Format 1-based line-numbered source text and optional collapsed method summaries."""
    if sym.start_line < 1 or sym.end_line < sym.start_line:
        return ("", [])

    folded: dict[int, tuple[int, str]] = {}
    collapsed_methods: list[str] = []
    if (
        collapse_class_methods
        and sym.kind is SymbolKind.CLASS
        and isinstance(ast_node, ast.ClassDef)
    ):
        for child in ast_node.body:
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) or not child.body:
                continue
            body_start = child.body[0].lineno
            body_end = child.end_lineno or child.lineno
            if body_start > child.lineno and body_end >= body_start:
                body_line = doc.lines[body_start - 1]
                indent = body_line[: len(body_line) - len(body_line.lstrip())]
                if not indent:
                    header_line = doc.lines[child.lineno - 1]
                    header_indent = header_line[: len(header_line) - len(header_line.lstrip())]
                    indent = f"{header_indent}    "
                folded[body_start] = (body_end, f"{indent}...  # L{body_start}-{body_end}")
                collapsed_methods.append(
                    f"{format_signature(child)}  # L{child.lineno}-{body_end}"
                )

    width = len(str(sym.end_line))
    rendered: list[str] = []
    lineno = sym.start_line
    while lineno <= sym.end_line and lineno <= len(doc.lines):
        if lineno in folded:
            fold_end, placeholder = folded[lineno]
            rendered.append(f"{lineno:>{width}} | {placeholder}")
            lineno = fold_end + 1
            continue
        rendered.append(f"{lineno:>{width}} | {doc.lines[lineno - 1]}")
        lineno += 1
    return ("\n".join(rendered), collapsed_methods)


def slice_symbol(
    source: SourceDocument | ParsedSource,
    target: str,
    *,
    include_context: bool = True,
    collapse_class_methods: bool = True,
    workspace_root: Path | None = None,
) -> SymbolSlice:
    """Return a 1-based line-numbered slice of `target` with local dependency context."""
    parsed = ensure_parsed(source)
    extracted = extract_file(parsed, workspace_root=workspace_root)
    sym = _resolve_target_symbol(extracted.symbols, target)
    ast_node = _find_ast_node(parsed.tree, sym)

    source_text, collapsed_methods = _render_numbered_slice(
        parsed.document,
        sym,
        ast_node,
        collapse_class_methods=collapse_class_methods,
    )
    context_imports = _collect_context_imports(parsed.tree, ast_node) if include_context else []
    referenced_fields: list[str] = []
    if include_context:
        referenced_fields = sorted(
            {
                f"self.{node.attr}"
                for node in ast.walk(ast_node)
                if is_self_attr(node)
            }
        )

    return SymbolSlice(
        qualname=sym.qualname,
        file_path=str(parsed.document.path),
        kind=sym.kind,
        start_line=sym.start_line,
        end_line=sym.end_line,
        ast_hash=sym.ast_hash,
        source=source_text,
        context_imports=context_imports,
        referenced_fields=referenced_fields,
        collapsed_methods=collapsed_methods,
    )


def _stub_or_source_for_origin(origin: Path) -> Path | None:
    """Resolve an import spec origin to a readable `.py` or `.pyi` path if present."""
    if origin.suffix in PYTHON_SUFFIXES and origin.exists():
        return origin
    for candidate in (
        origin.with_suffix(".pyi"),
        origin.with_name(f"{origin.name.split('.', 1)[0]}.pyi"),
    ):
        if candidate.exists():
            return candidate
    return None


def _first_existing_python_file(base: Path) -> Path | None:
    """Return the first existing `.pyi`, `.py`, or package `__init__` path for `base`."""
    for candidate in (
        base.with_suffix(".pyi"),
        base.with_suffix(".py"),
        base / "__init__.pyi",
        base / "__init__.py",
    ):
        if candidate.exists():
            return candidate
    return None


def resolve_module_source(module_name: str) -> Path:
    """Locate `.py` or `.pyi` source for `module_name` via `importlib.util.find_spec`."""
    try:
        spec = importlib.util.find_spec(module_name)
    except (ImportError, ModuleNotFoundError, ValueError) as exc:
        raise LookupError(f"Module {module_name!r} could not be resolved: {exc}") from exc
    if spec is None:
        raise LookupError(f"Module {module_name!r} not found")
    if spec.origin and spec.origin not in ("built-in", "frozen"):
        resolved = _stub_or_source_for_origin(Path(spec.origin))
        if resolved is not None:
            return resolved
    if spec.submodule_search_locations:
        for loc in spec.submodule_search_locations:
            for name in ("__init__.pyi", "__init__.py"):
                init_path = Path(loc) / name
                if init_path.exists():
                    return init_path
    raise LookupError(f"No readable .py/.pyi source for module {module_name!r}")


def _resolve_relative_import_file(
    current_file: Path,
    level: int,
    module: str | None,
) -> Path | None:
    """Resolve a relative `from .sub import ...` target file on disk without importing it."""
    anchor = current_file.parent
    for _ in range(level - 1):
        anchor = anchor.parent
    target_base = anchor.joinpath(*module.split(".")) if module else anchor
    return _first_existing_python_file(target_base)


def _build_contract(
    extracted: ExtractionResult,
    sym: SymbolNode,
    symbol_name: str,
    file_path: Path,
    module_name: str,
) -> ExternalContract:
    """Construct an `ExternalContract` with public direct member signatures."""
    members: list[str] = []
    if sym.kind is SymbolKind.CLASS:
        members = [
            child.signature or child.name
            for child in extracted.symbols
            if child.parent_qualname == sym.qualname and not _is_private(child.name)
        ]
    return ExternalContract(
        module=module_name,
        symbol=symbol_name,
        file_path=str(file_path),
        kind=sym.kind,
        signature=sym.signature or sym.name,
        docstring=sym.docstring,
        members=members,
    )


def _find_direct_symbol(extracted: ExtractionResult, symbol_name: str) -> SymbolNode | None:
    """Find a direct non-module symbol matching `symbol_name`, preferring top-level defs."""
    candidates = [sym for sym in extracted.symbols if sym.kind is not SymbolKind.MODULE]
    for sym in candidates:
        if sym.parent_qualname == extracted.module_qualname and sym.name == symbol_name:
            return sym
    for sym in candidates:
        if sym.qualname.endswith(f".{symbol_name}") or sym.name == symbol_name:
            return sym
    return None


def read_external_contract(
    file_path: Path | str,
    symbol_name: str,
    *,
    module_name: str | None = None,
) -> ExternalContract:
    """Read signature, docstring, and public members of `symbol_name` from `.py`/`.pyi`."""
    raw_path = Path(file_path)
    target_path = raw_path if raw_path.exists() else resolve_module_source(str(file_path))
    resolved_module = module_name or (
        str(file_path) if not raw_path.exists() else target_path.stem
    )

    parsed = parse_source(SourceDocument.from_path(target_path))
    extracted = extract_file(parsed, compute_hashes=False)
    sym = _find_direct_symbol(extracted, symbol_name)
    if sym is not None:
        return _build_contract(extracted, sym, symbol_name, target_path, resolved_module)

    # Follow one bounded re-export hop (e.g., pydantic/__init__.py or pathlib/__init__.py).
    named_targets: list[tuple[Path, str]] = []
    star_targets: list[tuple[Path, str]] = []
    for node in ast.walk(parsed.tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        matched_orig = next(
            (alias.name for alias in node.names if (alias.asname or alias.name) == symbol_name),
            None,
        )
        has_star = any(alias.name == "*" for alias in node.names)
        if matched_orig is None and not (has_star and node.level > 0):
            continue

        reexport_path: Path | None = None
        if node.level > 0:
            reexport_path = _resolve_relative_import_file(target_path, node.level, node.module)
        elif node.module and matched_orig is not None:
            try:
                reexport_path = resolve_module_source(node.module)
            except LookupError:
                reexport_path = None
        if reexport_path is None or reexport_path == target_path:
            continue

        if matched_orig is not None:
            named_targets.append((reexport_path, matched_orig))
        else:
            star_targets.append((reexport_path, symbol_name))

    seen: set[tuple[Path, str]] = set()
    for candidate, lookup_name in (*named_targets, *star_targets):
        if (candidate, lookup_name) in seen:
            continue
        seen.add((candidate, lookup_name))
        sub_parsed = parse_source(SourceDocument.from_path(candidate))
        sub_extracted = extract_file(sub_parsed, compute_hashes=False)
        sub_sym = _find_direct_symbol(sub_extracted, lookup_name)
        if sub_sym is not None:
            return _build_contract(
                sub_extracted, sub_sym, symbol_name, candidate, resolved_module
            )

    raise LookupError(f"Symbol {symbol_name!r} not found in {target_path}")
