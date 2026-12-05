"""Rename-tolerant AST hashing and single-line signature formatting."""

from __future__ import annotations

import ast
import copy
import hashlib
import symtable

_BODY_NODES = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def find_child_scope(
    scope: symtable.SymbolTable | None,
    scope_type: str,
    name: str,
    lineno: int,
) -> symtable.SymbolTable | None:
    """Return the child `symtable` matching `(scope_type, name, lineno)` if present."""
    if scope is None:
        return None
    fallback: symtable.SymbolTable | None = None
    for child in scope.get_children():
        if child.get_type() == scope_type and child.get_name() == name:
            if child.get_lineno() == lineno:
                return child
            fallback = fallback or child
    return fallback


def _strip_leading_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    """Drop leading string-literal docstring statement from a suite copy."""
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return list(body)


def format_signature(node: ast.AST) -> str:
    """Return a clean single-line definition signature for `node` via `ast.unparse`."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        stub = copy.copy(node)
        stub.body = [ast.Pass()]
        stub.decorator_list = []
        return ast.unparse(stub).split("\n", 1)[0]
    if isinstance(node, (ast.AnnAssign, ast.Assign)):
        return ast.unparse(node).split("\n", 1)[0]
    return ""


def compute_signature_hash(node: ast.AST) -> str:
    """Return a 16-char SHA-256 hash of `node`'s normalized header signature."""
    return hashlib.sha256(format_signature(node).encode("utf-8")).hexdigest()[:16]


class _AstNormalizer(ast.NodeTransformer):
    """Anonymize function-local and parameter names using `symtable` scopes."""

    def __init__(self, root_scope: symtable.SymbolTable | None) -> None:
        """Initialize the scope stack with an optional starting `symtable`."""
        self._scopes: list[tuple[symtable.SymbolTable | None, dict[str, str]]] = [
            (root_scope, {})
        ]
        self._counter = 0

    def _alias_for(self, name: str) -> str:
        """Return existing or newly allocated `_vN` alias for a bound identifier."""
        scope, mapping = self._scopes[-1]
        if name in mapping:
            return mapping[name]
        if scope is not None and scope.get_type() == "function":
            try:
                sym = scope.lookup(name)
            except KeyError:
                sym = None
            if sym is not None:
                if (
                    (sym.is_local() or sym.is_parameter())
                    and not sym.is_imported()
                    and not sym.is_global()
                ):
                    alias = f"_v{self._counter}"
                    self._counter += 1
                    mapping[name] = alias
                    return alias
                if sym.is_free() and not sym.is_global():
                    for _, parent_map in reversed(self._scopes[:-1]):
                        if name in parent_map:
                            return parent_map[name]
        return name

    def _visit_nested_def(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
        scope_type: str,
    ) -> ast.AST:
        """Strip child docstring and traverse under its child `symtable` scope."""
        parent_scope, _ = self._scopes[-1]
        child_scope = find_child_scope(parent_scope, scope_type, node.name, node.lineno)
        node.body = _strip_leading_docstring(node.body)
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and parent_scope is not None
            and parent_scope.get_type() == "function"
        ):
            # Nested function names themselves are local bindings in an enclosing function.
            node.name = self._alias_for(node.name)
        self._scopes.append((child_scope, {}))
        try:
            return self.generic_visit(node)
        finally:
            self._scopes.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        """Normalize a nested synchronous function definition."""
        return self._visit_nested_def(node, "function")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        """Normalize a nested asynchronous function definition."""
        return self._visit_nested_def(node, "function")

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        """Normalize a nested class definition while preserving public structure."""
        return self._visit_nested_def(node, "class")

    def visit_arg(self, node: ast.arg) -> ast.AST:
        """Anonymize a parameter name and visit its type annotation if present."""
        node.arg = self._alias_for(node.arg)
        return self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> ast.AST:
        """Anonymize a local/parameter `Name` while preserving globals and imports."""
        node.id = self._alias_for(node.id)
        return node

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> ast.AST:
        """Anonymize `except ... as <name>` exception binding when local."""
        if node.name is not None:
            node.name = self._alias_for(node.name)
        return self.generic_visit(node)


def compute_ast_hash(
    node: ast.AST,
    symtable_scope: symtable.SymbolTable | None = None,
) -> str:
    """Return a 16-char SHA-256 hash invariant to comments, docstrings, and local renames."""
    cloned = copy.deepcopy(node)
    if isinstance(cloned, _BODY_NODES):
        cloned.body = _strip_leading_docstring(cloned.body)
    if isinstance(cloned, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        cloned.name = "_sym"
    normalizer = _AstNormalizer(symtable_scope)
    normalized = normalizer.generic_visit(cloned)
    return hashlib.sha256(
        ast.dump(normalized, include_attributes=False).encode("utf-8")
    ).hexdigest()[:16]
