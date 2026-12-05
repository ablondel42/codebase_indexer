"""Rename-tolerant AST hashing and single-line signature formatting."""

from __future__ import annotations

import ast
import copy
import hashlib
import symtable
from collections.abc import Iterator

_HASH_LEN = 16
_BODY_NODES = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _short_sha256(text: str) -> str:
    """Return a truncated lowercase hex SHA-256 digest of UTF-8 `text`."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:_HASH_LEN]


def iter_function_args(args: ast.arguments) -> Iterator[ast.arg]:
    """Yield all `ast.arg` nodes across positional, keyword, vararg, and kwarg."""
    yield from args.posonlyargs
    yield from args.args
    yield from args.kwonlyargs
    if args.vararg is not None:
        yield args.vararg
    if args.kwarg is not None:
        yield args.kwarg


def find_child_scope(
    scope: symtable.SymbolTable | None,
    scope_type: str,
    name: str,
    lineno: int,
) -> symtable.SymbolTable | None:
    """Return the child `symtable` matching `(scope_type, name, lineno)` if present."""
    if scope is None:
        return None
    for child in scope.get_children():
        if (
            child.get_type() == scope_type
            and child.get_name() == name
            and child.get_lineno() == lineno
        ):
            return child
    return None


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
    return _short_sha256(format_signature(node))


class _AstNormalizer(ast.NodeTransformer):
    """Anonymize function-local and parameter names using `symtable` scopes."""

    def __init__(self, root_scope: symtable.SymbolTable | None) -> None:
        """Initialize the scope stack with an optional starting `symtable`."""
        self._scopes: list[tuple[symtable.SymbolTable | None, dict[str, str]]] = [
            (root_scope, {})
        ]
        self._counter = 0

    def _allocate_in_scope(self, mapping: dict[str, str], name: str) -> str:
        """Return existing or newly allocated `_vN` alias stored in `mapping`."""
        if name not in mapping:
            mapping[name] = f"_v{self._counter}"
            self._counter += 1
        return mapping[name]

    def _is_bound_local(self, scope: symtable.SymbolTable, name: str) -> bool:
        """Return True when `name` is a local or parameter bound inside a function scope."""
        if scope.get_type() != "function":
            return False
        try:
            sym = scope.lookup(name)
        except KeyError:
            return False
        return (
            (sym.is_local() or sym.is_parameter())
            and not sym.is_imported()
            and not sym.is_global()
        )

    def _alias_for(self, name: str) -> str:
        """Return existing or newly allocated `_vN` alias for a bound identifier."""
        scope, mapping = self._scopes[-1]
        if name in mapping:
            return mapping[name]
        if scope is None:
            return name
        if self._is_bound_local(scope, name):
            return self._allocate_in_scope(mapping, name)
        try:
            sym = scope.lookup(name)
        except KeyError:
            return name
        if sym.is_free() and not sym.is_global():
            for parent_scope, parent_map in reversed(self._scopes[:-1]):
                if name in parent_map:
                    return parent_map[name]
                if parent_scope is not None and self._is_bound_local(parent_scope, name):
                    return self._allocate_in_scope(parent_map, name)
        return name

    def _visit_nested_func(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> ast.AST:
        """Visit a nested function evaluating signature/decorators in parent scope first."""
        parent_scope, _ = self._scopes[-1]
        child_scope = find_child_scope(parent_scope, "function", node.name, node.lineno)

        node.decorator_list = [self.visit(dec) for dec in node.decorator_list]
        node.type_params = [self.visit(tp) for tp in node.type_params]
        node.args.defaults = [self.visit(val) for val in node.args.defaults]
        node.args.kw_defaults = [
            self.visit(val) if val is not None else None for val in node.args.kw_defaults
        ]
        for arg in iter_function_args(node.args):
            if arg.annotation is not None:
                arg.annotation = self.visit(arg.annotation)
        if node.returns is not None:
            node.returns = self.visit(node.returns)
        if parent_scope is not None and parent_scope.get_type() == "function":
            node.name = self._alias_for(node.name)

        node.body = _strip_leading_docstring(node.body)
        self._scopes.append((child_scope, {}))
        try:
            for arg in iter_function_args(node.args):
                arg.arg = self._alias_for(arg.arg)
            node.body = [self.visit(stmt) for stmt in node.body]
            return node
        finally:
            self._scopes.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        """Normalize a nested synchronous function definition."""
        return self._visit_nested_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        """Normalize a nested asynchronous function definition."""
        return self._visit_nested_func(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        """Normalize a nested class definition while preserving public structure."""
        parent_scope, _ = self._scopes[-1]
        child_scope = find_child_scope(parent_scope, "class", node.name, node.lineno)

        node.decorator_list = [self.visit(dec) for dec in node.decorator_list]
        node.type_params = [self.visit(tp) for tp in node.type_params]
        node.bases = [self.visit(base) for base in node.bases]
        node.keywords = [self.visit(kw) for kw in node.keywords]
        if parent_scope is not None and parent_scope.get_type() == "function":
            node.name = self._alias_for(node.name)

        node.body = _strip_leading_docstring(node.body)
        self._scopes.append((child_scope, {}))
        try:
            node.body = [self.visit(stmt) for stmt in node.body]
            return node
        finally:
            self._scopes.pop()

    def visit_arg(self, node: ast.arg) -> ast.AST:
        """Anonymize a parameter name and visit its type annotation if present."""
        node.arg = self._alias_for(node.arg)
        return self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> ast.AST:
        """Anonymize a local/parameter `Name` while preserving globals and imports."""
        node.id = self._alias_for(node.id)
        return node

    def visit_Nonlocal(self, node: ast.Nonlocal) -> ast.AST:
        """Anonymize `nonlocal` binding names using enclosing scope aliases."""
        node.names = [self._alias_for(name) for name in node.names]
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
    return _short_sha256(ast.dump(normalized, include_attributes=False))
