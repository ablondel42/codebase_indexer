"""Pure static Python AST extractor emitting symbols, edges, and reference sites."""

from __future__ import annotations

import ast
import symtable
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from core.ast.hashing import (
    compute_ast_hash,
    compute_signature_hash,
    find_child_scope,
    format_signature,
    iter_function_args,
)
from core.models import Edge, EdgeKind, ReferenceSite, SymbolKind, SymbolNode
from core.source import ParsedSource, SourceDocument, ensure_parsed


@dataclass(frozen=True)
class ExtractionResult:
    """Symbols, directed edges, and unresolved reference sites extracted from one file."""

    module_qualname: str
    symbols: list[SymbolNode]
    edges: list[Edge]
    references: list[ReferenceSite]


def module_qualname_for_path(
    path: Path,
    workspace_root: Path | None = None,
    *,
    source_roots: tuple[str, ...] = ("src",),
) -> str:
    """Compute canonical dotted module qualname from `path` relative to `workspace_root`."""
    if str(path) == "<memory>":
        return "<memory>"
    resolved = path.resolve()
    if workspace_root is None:
        return resolved.stem
    resolved_root = workspace_root.resolve()
    try:
        rel = resolved.relative_to(resolved_root)
    except ValueError:
        return resolved.stem
    parts = list(rel.parts)
    if (
        parts
        and parts[0] in source_roots
        and len(parts) > 1
        and not (resolved_root / parts[0] / "__init__.py").exists()
    ):
        parts = parts[1:]
    parts[-1] = Path(parts[-1]).stem
    if parts[-1] == "__init__" and len(parts) > 1:
        parts.pop()
    return ".".join(parts) or resolved.stem


def node_start_line(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> int:
    """Return the 1-based start line including any leading decorators."""
    return node.decorator_list[0].lineno if node.decorator_list else node.lineno


def is_self_attr(node: ast.AST) -> TypeGuard[ast.Attribute]:
    """Return True when `node` is an attribute reference directly on `self`."""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    )


def expr_target_coord(expr: ast.expr) -> tuple[str, int, int]:
    """Return `(label, 1-based line, 0-based UTF-8 col)` pointing at the leaf symbol."""
    if isinstance(expr, ast.Attribute):
        attr_col = (expr.end_col_offset or expr.col_offset) - len(expr.attr.encode("utf-8"))
        return (ast.unparse(expr), expr.end_lineno or expr.lineno, max(0, attr_col))
    if isinstance(expr, ast.Name):
        return (expr.id, expr.lineno, expr.col_offset)
    return (ast.unparse(expr), expr.lineno, expr.col_offset)


def _iter_ref_exprs(expr: ast.expr | None) -> Iterator[ast.expr]:
    """Yield leaf `Name` and `Attribute` nodes embedded inside an annotation or tuple."""
    if expr is None or isinstance(expr, ast.Constant):
        return
    if isinstance(expr, (ast.Name, ast.Attribute)):
        yield expr
        return
    for child in ast.iter_child_nodes(expr):
        if isinstance(child, ast.expr):
            yield from _iter_ref_exprs(child)


def iter_assign_targets(target: ast.expr) -> Iterator[ast.expr]:
    """Flatten tuple/list/starred assignment targets into individual target expressions."""
    if isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            yield from iter_assign_targets(elt)
    elif isinstance(target, ast.Starred):
        yield from iter_assign_targets(target.value)
    else:
        yield target


class _FileExtractor(ast.NodeVisitor):
    """Single-file AST visitor collecting all 8 `SymbolKind`s, 7 `EdgeKind`s, and refs."""

    def __init__(
        self,
        parsed: ParsedSource,
        module_qualname: str,
        *,
        compute_hashes: bool = True,
    ) -> None:
        """Initialize extractor state for a parsed Python document."""
        self._doc = parsed.document
        self._file_path = str(self._doc.path)
        self._module_qualname = module_qualname
        self._compute_hashes = compute_hashes
        self._is_package = self._doc.path.stem == "__init__"
        self._module_defs = {
            stmt.name
            for stmt in parsed.tree.body
            if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self._imports: dict[str, str] = {}
        self._seen_value_symbols: set[str] = set()
        self._scopes: list[tuple[str, SymbolKind, symtable.SymbolTable | None]] = []
        self.symbols: list[SymbolNode] = []
        self.edges: list[Edge] = []
        self.references: list[ReferenceSite] = []

        line_count = len(self._doc.lines)
        self.symbols.append(
            SymbolNode(
                qualname=module_qualname,
                name=module_qualname.rsplit(".", 1)[-1],
                kind=SymbolKind.MODULE,
                file_path=self._file_path,
                start_line=1 if line_count else 0,
                end_line=line_count,
                ast_hash=compute_ast_hash(parsed.tree, parsed.symtable) if compute_hashes else "",
                docstring=ast.get_docstring(parsed.tree),
            )
        )
        self._scopes.append((module_qualname, SymbolKind.MODULE, parsed.symtable))

    def _enclosing_class_qualname(self) -> str | None:
        """Return nearest enclosing class qualname on the scope stack, if any."""
        for qualname, kind, _ in reversed(self._scopes):
            if kind is SymbolKind.CLASS:
                return qualname
        return None

    def _resolve_static_target(self, raw_name: str) -> str:
        """Resolve `raw_name` via module imports or module-level definitions when unambiguous."""
        head, _, tail = raw_name.partition(".")
        if head in self._imports:
            mapped = self._imports[head]
            return f"{mapped}.{tail}" if tail else mapped
        if not tail and head in self._module_defs:
            return f"{self._module_qualname}.{head}"
        return raw_name

    def _record_edge(self, target_expr: ast.expr, kind: EdgeKind) -> None:
        """Emit an unresolved static `Edge` and queue a UTF-8 `ReferenceSite` for LSP."""
        source_qualname, _, _ = self._scopes[-1]
        raw_name, line, col = expr_target_coord(target_expr)
        self.edges.append(
            Edge(
                source_qualname=source_qualname,
                target_qualname=self._resolve_static_target(raw_name),
                kind=kind,
                file_path=self._file_path,
                line=line,
                col=col,
                resolved=False,
            )
        )
        self.references.append(
            ReferenceSite(
                source_qualname=source_qualname,
                name=raw_name,
                edge_hint=kind,
                file_path=self._file_path,
                line=line,
                col=col,
            )
        )

    def _record_type_refs(self, annotation: ast.expr | None) -> None:
        """Emit `TYPE` edges and reference sites for names referenced inside `annotation`."""
        for ref_expr in _iter_ref_exprs(annotation):
            self._record_edge(ref_expr, EdgeKind.TYPE)

    def _record_mutation(self, target: ast.expr, *, allow_bare_name: bool) -> None:
        """Emit a `MUTATES` edge and reference site for an attribute, subscript, or target."""
        unwrapped = target
        while isinstance(unwrapped, ast.Subscript):
            unwrapped = unwrapped.value
        if isinstance(target, (ast.Attribute, ast.Subscript)) or (
            allow_bare_name and isinstance(unwrapped, ast.Name)
        ):
            self._record_edge(unwrapped, EdgeKind.MUTATES)

    def _emit_field_or_variable(
        self,
        target: ast.expr,
        stmt: ast.Assign | ast.AnnAssign,
        annotation: ast.expr | None,
    ) -> None:
        """Emit `VARIABLE` at module scope or `FIELD` at class/`self.` method scope."""
        parent_qualname, parent_kind, _ = self._scopes[-1]
        if isinstance(target, ast.Name) and parent_kind in (SymbolKind.MODULE, SymbolKind.CLASS):
            kind = SymbolKind.VARIABLE if parent_kind is SymbolKind.MODULE else SymbolKind.FIELD
            name = target.id
            sym_parent = parent_qualname
            start_line = stmt.lineno
            start_col = target.col_offset
            end_col = target.end_col_offset or target.col_offset
        elif is_self_attr(target) and parent_kind in (
            SymbolKind.METHOD,
            SymbolKind.ASYNC_METHOD,
        ):
            cls_qualname = self._enclosing_class_qualname()
            if cls_qualname is None:
                return
            kind = SymbolKind.FIELD
            name = target.attr
            sym_parent = cls_qualname
            _, start_line, start_col = expr_target_coord(target)
            end_col = target.end_col_offset or start_col
        else:
            return

        qualname = f"{sym_parent}.{name}"
        if qualname in self._seen_value_symbols:
            return
        self._seen_value_symbols.add(qualname)

        self.symbols.append(
            SymbolNode(
                qualname=qualname,
                name=name,
                kind=kind,
                file_path=self._file_path,
                start_line=start_line,
                end_line=stmt.end_lineno or stmt.lineno,
                start_col=start_col,
                end_col=end_col,
                signature=format_signature(stmt),
                ast_hash=compute_ast_hash(stmt) if self._compute_hashes else "",
                signature_hash=compute_signature_hash(stmt) if self._compute_hashes else "",
                parent_qualname=sym_parent,
                return_type=ast.unparse(annotation) if annotation is not None else None,
            )
        )

    def _visit_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        *,
        is_async: bool,
    ) -> None:
        """Extract a function or method symbol, its type annotations, and its body."""
        parent_qualname, parent_kind, parent_symtable = self._scopes[-1]
        qualname = f"{parent_qualname}.{node.name}"
        if parent_kind is SymbolKind.CLASS:
            kind = SymbolKind.ASYNC_METHOD if is_async else SymbolKind.METHOD
        else:
            kind = SymbolKind.ASYNC_FUNCTION if is_async else SymbolKind.FUNCTION

        child_scope = find_child_scope(parent_symtable, "function", node.name, node.lineno)
        self.symbols.append(
            SymbolNode(
                qualname=qualname,
                name=node.name,
                kind=kind,
                file_path=self._file_path,
                start_line=node_start_line(node),
                end_line=node.end_lineno or node.lineno,
                start_col=node.col_offset,
                end_col=node.end_col_offset or node.col_offset,
                signature=format_signature(node),
                docstring=ast.get_docstring(node),
                ast_hash=compute_ast_hash(node, child_scope) if self._compute_hashes else "",
                signature_hash=compute_signature_hash(node) if self._compute_hashes else "",
                parent_qualname=parent_qualname,
                return_type=ast.unparse(node.returns) if node.returns is not None else None,
                decorators=[ast.unparse(dec) for dec in node.decorator_list],
            )
        )

        # Record parameter/return TYPE edges under the function's own scope.
        self._scopes.append((qualname, kind, child_scope))
        try:
            for arg in iter_function_args(node.args):
                self._record_type_refs(arg.annotation)
            self._record_type_refs(node.returns)
            self.generic_visit(node)
        finally:
            self._scopes.pop()

    def visit_Import(self, node: ast.Import) -> None:
        """Extract `import ...` module edges and bind local import aliases."""
        source_qualname, _, _ = self._scopes[-1]
        for alias in node.names:
            local_name = alias.asname or alias.name.split(".", 1)[0]
            self._imports[local_name] = alias.name if alias.asname else local_name
            self.edges.append(
                Edge(
                    source_qualname=source_qualname,
                    target_qualname=alias.name,
                    kind=EdgeKind.IMPORTS,
                    file_path=self._file_path,
                    line=node.lineno,
                    col=node.col_offset,
                    resolved=True,
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Extract `from ... import ...` edges resolving relative package imports."""
        source_qualname, _, _ = self._scopes[-1]
        if node.level > 0:
            mod_parts = self._module_qualname.split(".")
            pkg_parts = mod_parts if self._is_package else mod_parts[:-1]
            climb = node.level - 1
            anchor = pkg_parts[: len(pkg_parts) - climb] if climb <= len(pkg_parts) else []
            suffix = node.module.split(".") if node.module else []
            base_mod = ".".join([*anchor, *suffix])
        else:
            base_mod = node.module or ""

        for alias in node.names:
            target = (
                f"{base_mod}.{alias.name}"
                if base_mod and alias.name != "*"
                else (base_mod or alias.name)
            )
            if alias.name != "*":
                self._imports[alias.asname or alias.name] = target
            self.edges.append(
                Edge(
                    source_qualname=source_qualname,
                    target_qualname=target,
                    kind=EdgeKind.IMPORTS,
                    file_path=self._file_path,
                    line=node.lineno,
                    col=node.col_offset,
                    resolved=bool(base_mod),
                )
            )

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Extract a class symbol, its base-class inheritance edges, and body members."""
        parent_qualname, _, parent_symtable = self._scopes[-1]
        qualname = f"{parent_qualname}.{node.name}"
        child_scope = find_child_scope(parent_symtable, "class", node.name, node.lineno)
        self.symbols.append(
            SymbolNode(
                qualname=qualname,
                name=node.name,
                kind=SymbolKind.CLASS,
                file_path=self._file_path,
                start_line=node_start_line(node),
                end_line=node.end_lineno or node.lineno,
                start_col=node.col_offset,
                end_col=node.end_col_offset or node.col_offset,
                signature=format_signature(node),
                docstring=ast.get_docstring(node),
                ast_hash=compute_ast_hash(node, child_scope) if self._compute_hashes else "",
                signature_hash=compute_signature_hash(node) if self._compute_hashes else "",
                parent_qualname=parent_qualname,
                decorators=[ast.unparse(dec) for dec in node.decorator_list],
            )
        )
        self._scopes.append((qualname, SymbolKind.CLASS, child_scope))
        try:
            for base in node.bases:
                self._record_edge(base, EdgeKind.INHERITS)
            self.generic_visit(node)
        finally:
            self._scopes.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Extract a synchronous function or method."""
        self._visit_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Extract an asynchronous function or method."""
        self._visit_function(node, is_async=True)

    def visit_Assign(self, node: ast.Assign) -> None:
        """Extract module variables, class/`self.` fields, and attribute/subscript mutations."""
        for raw_target in node.targets:
            for target in iter_assign_targets(raw_target):
                self._emit_field_or_variable(target, node, None)
                self._record_mutation(target, allow_bare_name=False)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """Extract annotated variables, fields, `TYPE` edges, and attr/subscript mutations."""
        self._emit_field_or_variable(node.target, node, node.annotation)
        self._record_type_refs(node.annotation)
        self._record_mutation(node.target, allow_bare_name=False)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        """Record `MUTATES` edge for augmented assignment targets (`+=`, `-=`, etc.)."""
        self._record_mutation(node.target, allow_bare_name=True)
        self.generic_visit(node)

    def visit_Delete(self, node: ast.Delete) -> None:
        """Record `MUTATES` edge for `del` targets."""
        for raw_target in node.targets:
            for target in iter_assign_targets(raw_target):
                self._record_mutation(target, allow_bare_name=True)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        """Record a `CALLS` edge and visit nested arguments and chained calls."""
        self._record_edge(node.func, EdgeKind.CALLS)
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        """Record a `RAISES` edge and visit exception arguments and `from` cause."""
        if node.exc is not None:
            if isinstance(node.exc, ast.Call):
                self._record_edge(node.exc.func, EdgeKind.RAISES)
                for arg in node.exc.args:
                    self.visit(arg)
                for kw in node.exc.keywords:
                    self.visit(kw.value)
            else:
                self._record_edge(node.exc, EdgeKind.RAISES)
                self.visit(node.exc)
        if node.cause is not None:
            self.visit(node.cause)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        """Record `CATCHES` edges for caught exception type expressions."""
        for exc_expr in _iter_ref_exprs(node.type):
            self._record_edge(exc_expr, EdgeKind.CATCHES)
        self.generic_visit(node)


def extract_file(
    source: SourceDocument | ParsedSource,
    workspace_root: Path | None = None,
    *,
    compute_hashes: bool = True,
) -> ExtractionResult:
    """Run static AST extraction over `source` returning symbols, edges, and references."""
    parsed = ensure_parsed(source)
    mod_qualname = module_qualname_for_path(parsed.document.path, workspace_root)
    extractor = _FileExtractor(parsed, mod_qualname, compute_hashes=compute_hashes)
    extractor.generic_visit(parsed.tree)
    return ExtractionResult(
        module_qualname=mod_qualname,
        symbols=extractor.symbols,
        edges=extractor.edges,
        references=extractor.references,
    )


def symbol_at_line(
    source: SourceDocument | ParsedSource | ExtractionResult,
    line: int,
    workspace_root: Path | None = None,
    *,
    col: int | None = None,
) -> SymbolNode | None:
    """Return the innermost extracted `SymbolNode` covering 1-based `line`, or `None`."""
    if line < 1:
        return None
    if isinstance(source, ExtractionResult):
        result = source
    else:
        parsed = ensure_parsed(source)
        if line > len(parsed.document.lines):
            return None
        result = extract_file(parsed, workspace_root=workspace_root, compute_hashes=False)
    matches = [sym for sym in result.symbols if sym.start_line <= line <= sym.end_line]
    narrower = [sym for sym in matches if sym.kind is not SymbolKind.MODULE]
    if narrower:
        return min(
            narrower,
            key=lambda sym: (
                sym.end_line - sym.start_line,
                -sym.start_line,
                0 if col is not None and sym.start_col <= col <= sym.end_col else 1,
            ),
        )
    return matches[0] if matches else None
