"""AST-based import boundary tests enforcing core module isolation."""

from __future__ import annotations

import ast
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_ROOT = _REPO_ROOT / "src"
_CORE_ROOT = _SRC_ROOT / "core"


def _collect_imported_modules(file_path: Path, src_root: Path) -> set[str]:
    """Collect absolute module names imported via any Python import syntax in `file_path`."""
    resolved_src = src_root.resolve()
    resolved_file = file_path.resolve()
    pkg_parts = list(resolved_file.relative_to(resolved_src).parts[:-1])
    tree = ast.parse(resolved_file.read_text(encoding="utf-8"), filename=str(resolved_file))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                climb = node.level - 1
                anchor = pkg_parts[: len(pkg_parts) - climb] if climb <= len(pkg_parts) else []
                suffix = node.module.split(".") if node.module else []
                base_mod = ".".join([*anchor, *suffix])
            else:
                base_mod = node.module or ""

            if base_mod:
                imported.add(base_mod)
            for alias in node.names:
                if alias.name == "*":
                    continue
                imported.add(f"{base_mod}.{alias.name}" if base_mod else alias.name)
    return imported


def _find_forbidden_imports(
    files: list[Path],
    src_root: Path,
    forbidden_prefixes: tuple[str, ...],
) -> list[tuple[Path, str]]:
    """Return `(file_path, imported_module)` violations matching any forbidden prefix."""
    violations: list[tuple[Path, str]] = []
    for file_path in files:
        for mod in sorted(_collect_imported_modules(file_path, src_root)):
            if any(
                mod == prefix or mod.startswith(f"{prefix}.") for prefix in forbidden_prefixes
            ):
                violations.append((file_path, mod))
    return violations


def test_ast_package_has_no_lsp_imports() -> None:
    """Assert `src/core/ast/` contains zero imports of `core.lsp`."""
    ast_files = sorted((_CORE_ROOT / "ast").glob("*.py"))
    assert ast_files
    assert _find_forbidden_imports(ast_files, _SRC_ROOT, ("core.lsp",)) == []


def test_lsp_package_has_no_ast_imports() -> None:
    """Assert `src/core/lsp/` contains zero imports of `ast` or `core.ast`."""
    lsp_files = sorted((_CORE_ROOT / "lsp").glob("*.py"))
    assert lsp_files
    assert _find_forbidden_imports(lsp_files, _SRC_ROOT, ("ast", "core.ast")) == []


def test_leaf_modules_have_no_upward_imports() -> None:
    """Assert leaf modules `models.py` and `source.py` do not depend on upper core layers."""
    leaf_files = [_CORE_ROOT / "models.py", _CORE_ROOT / "source.py"]
    assert all(path.is_file() for path in leaf_files)
    assert (
        _find_forbidden_imports(
            leaf_files,
            _SRC_ROOT,
            ("core.ast", "core.lsp", "core.indexer", "core.cli"),
        )
        == []
    )


def test_import_collector_catches_all_import_forms(tmp_path: Path) -> None:
    """Verify `_collect_imported_modules` catches dotted, package, and relative imports."""
    src_root = tmp_path / "src"
    ast_dir = src_root / "core" / "ast"
    ast_dir.mkdir(parents=True)
    sample = ast_dir / "bad.py"
    sample.write_text(
        "import ast\n"
        "import core.lsp\n"
        "from core import ast as ast_pkg, lsp\n"
        "from ..lsp import TyLspClient\n"
        "from ..lsp.client import LspError\n"
        "from .. import ast as rel_ast\n",
        encoding="utf-8",
    )

    imported = _collect_imported_modules(sample, src_root)
    assert {
        "ast",
        "core.lsp",
        "core.ast",
        "core.lsp.TyLspClient",
        "core.lsp.client",
    }.issubset(imported)
