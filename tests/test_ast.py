"""Unit tests for the pure static AST extractor, hashing, outlines, slicing, and contracts."""

from __future__ import annotations

import ast
import symtable
from pathlib import Path

import pytest

from core.ast import (
    compute_ast_hash,
    compute_signature_hash,
    extract_file,
    get_file_outline,
    module_qualname_for_path,
    read_external_contract,
    resolve_module_source,
    slice_symbol,
    symbol_at_line,
)
from core.models import EdgeKind, SymbolKind
from core.source import SourceDocument, parse_source


def test_extract_all_symbol_and_edge_kinds_with_utf8_coords(tmp_path: Path) -> None:
    """Verify all 8 `SymbolKind`s, 7 `EdgeKind`s, relative imports, and UTF-8 ref coords."""
    pkg_dir = tmp_path / "src" / "pkg"
    pkg_dir.mkdir(parents=True)
    target_file = pkg_dir / "worker.py"
    code = (
        'import os\n'
        'from .sub import BaseWorker, CustomErr\n'
        'from third import Config\n'
        '\n'
        'DEFAULT_MODE: str = "fast"\n'
        '\n'
        'def helper(cfg: Config) -> int:\n'
        '    return 1\n'
        '\n'
        'async def ping() -> None:\n'
        '    await _noop()\n'
        '\n'
        'class Worker(BaseWorker):\n'
        '    version: int = 1\n'
        '\n'
        '    @classmethod\n'
        '    def from_cfg(cls, cfg: Config) -> "Worker":\n'
        '        return cls()\n'
        '\n'
        '    async def run(self, cfg: Config) -> int:\n'
        '        local_var = 1\n'
        '        self.cache = {}\n'
        '        self.cache["k"] = local_var\n'
        '        local_var += 1\n'
        '        del self.cache["k"]\n'
        '        banner = "🚀 café"; res = cfg.café_load()\n'
        '        try:\n'
        '            if not res:\n'
        '                raise ValueError(helper(cfg))\n'
        '        except (KeyError, CustomErr):\n'
        '            return helper(cfg)\n'
        '        return res\n'
    )
    target_file.write_text(code, encoding="utf-8")
    doc = SourceDocument.from_path(target_file)
    result = extract_file(doc, workspace_root=tmp_path)

    assert result.module_qualname == module_qualname_for_path(target_file, tmp_path) == "pkg.worker"

    sym_by_name = {sym.qualname: sym for sym in result.symbols}
    assert {sym.kind for sym in result.symbols} == set(SymbolKind)
    assert sym_by_name["pkg.worker"].kind is SymbolKind.MODULE
    assert sym_by_name["pkg.worker.DEFAULT_MODE"].kind is SymbolKind.VARIABLE
    assert sym_by_name["pkg.worker.helper"].kind is SymbolKind.FUNCTION
    assert sym_by_name["pkg.worker.ping"].kind is SymbolKind.ASYNC_FUNCTION
    assert sym_by_name["pkg.worker.Worker"].kind is SymbolKind.CLASS
    assert sym_by_name["pkg.worker.Worker.version"].kind is SymbolKind.FIELD
    assert sym_by_name["pkg.worker.Worker.cache"].kind is SymbolKind.FIELD
    assert sym_by_name["pkg.worker.Worker.from_cfg"].kind is SymbolKind.METHOD
    assert sym_by_name["pkg.worker.Worker.from_cfg"].start_line == 16
    assert sym_by_name["pkg.worker.Worker.run"].kind is SymbolKind.ASYNC_METHOD

    assert {edge.kind for edge in result.edges} == set(EdgeKind)
    import_targets = {e.target_qualname for e in result.edges if e.kind is EdgeKind.IMPORTS}
    assert {"os", "pkg.sub.BaseWorker", "pkg.sub.CustomErr", "third.Config"} <= import_targets

    inherits_targets = {e.target_qualname for e in result.edges if e.kind is EdgeKind.INHERITS}
    assert inherits_targets == {"pkg.sub.BaseWorker"}

    raises_targets = {e.target_qualname for e in result.edges if e.kind is EdgeKind.RAISES}
    calls_targets = {e.target_qualname for e in result.edges if e.kind is EdgeKind.CALLS}
    assert "ValueError" in raises_targets
    assert "ValueError" not in calls_targets
    assert "pkg.worker.helper" in calls_targets

    catches_targets = {e.target_qualname for e in result.edges if e.kind is EdgeKind.CATCHES}
    assert catches_targets == {"KeyError", "pkg.sub.CustomErr"}

    mutates_targets = {e.target_qualname for e in result.edges if e.kind is EdgeKind.MUTATES}
    # Bare initial assignment `local_var = 1` must NOT emit a mutation, whereas += / attr / del do.
    assert {"self.cache", "local_var"} <= mutates_targets
    assert "banner" not in mutates_targets
    assert "res" not in mutates_targets

    # Verify UTF-8 byte column of `cfg.café_load()` on line 26 after `"🚀 café"`.
    call_refs = [ref for ref in result.references if ref.name == "cfg.café_load"]
    assert len(call_refs) == 1
    line26_bytes = doc.lines[25].encode("utf-8")
    expected_col = line26_bytes.index(b"caf\xc3\xa9_load")
    assert call_refs[0].line == 26
    assert call_refs[0].col == expected_col
    assert call_refs[0].edge_hint is EdgeKind.CALLS


def test_symbol_at_line_picks_innermost_symbol() -> None:
    """Verify `symbol_at_line` resolves innermost decorated/field symbols and bounds."""
    code = (
        "class Box:\n"
        "    @property\n"
        "    def value(self) -> int:\n"
        "        self.cached = 42\n"
        "        return self.cached\n"
        "\n"
        "TOP = 1\n"
    )
    doc = SourceDocument.from_text(code, path="box.py")
    sym_cls = symbol_at_line(doc, 1)
    assert sym_cls is not None and sym_cls.name == "Box"
    # Line 2 decorator belongs to `value` rather than outer `Box`.
    sym_dec = symbol_at_line(doc, 2)
    assert sym_dec is not None and sym_dec.qualname.endswith(".Box.value")
    sym_field = symbol_at_line(doc, 4)
    assert sym_field is not None and sym_field.kind is SymbolKind.FIELD
    assert sym_field.name == "cached"
    sym_ret = symbol_at_line(doc, 5)
    assert sym_ret is not None and sym_ret.qualname.endswith(".Box.value")
    sym_blank = symbol_at_line(doc, 6)
    assert sym_blank is not None and sym_blank.kind is SymbolKind.MODULE
    assert symbol_at_line(doc, 0) is None
    assert symbol_at_line(doc, 99) is None


def test_ast_and_signature_hashes_rename_invariance_and_sensitivity() -> None:
    """Verify `ast_hash` tolerates local/param/symbol renames while reacting to semantics."""
    src_a = (
        "GLOBAL_SCALE = 10\n"
        "def compute_total(alpha: int, beta: int) -> int:\n"
        '    """Compute scaled total."""\n'
        "    try:\n"
        "        subtotal = (alpha + beta) * GLOBAL_SCALE\n"
        "    except ValueError as err:\n"
        "        return len(str(err))\n"
        "    return subtotal\n"
    )
    # Renamed function, swapped non-alphabetical parameter order, renamed locals & doc/comment.
    src_b = (
        "GLOBAL_SCALE = 10\n"
        "def calculate_sum(zeta: int, alpha: int) -> int:\n"
        '    """Different docstring completely ignored by ast_hash."""\n'
        "    # Extra comment\n"
        "    try:\n"
        "        result = (zeta + alpha) * GLOBAL_SCALE\n"
        "    except ValueError as exc:\n"
        "        return len(str(exc))\n"
        "    return result\n"
    )
    # Different return annotation only -> same ast body hash? No, return type is part of node AST,
    # while body-only edit keeps compute_signature_hash identical and changes compute_ast_hash.
    src_diff_body = src_a.replace("alpha + beta", "alpha - beta")
    src_diff_global = src_a.replace("* GLOBAL_SCALE", "* OTHER_SCALE")
    src_diff_sig = src_a.replace("-> int:", "-> float:")

    def _fn_node_and_scope(text: str) -> tuple[ast.FunctionDef, symtable.SymbolTable]:
        """Parse function node and its child symtable from snippet text."""
        parsed = parse_source(SourceDocument.from_text(text))
        fn = parsed.tree.body[1]
        assert isinstance(fn, ast.FunctionDef)
        return (fn, parsed.symtable.get_children()[0])

    fn_a, scope_a = _fn_node_and_scope(src_a)
    fn_b, scope_b = _fn_node_and_scope(src_b)
    fn_body, scope_body = _fn_node_and_scope(src_diff_body)
    fn_global, scope_global = _fn_node_and_scope(src_diff_global)
    fn_sig, scope_sig = _fn_node_and_scope(src_diff_sig)

    assert compute_ast_hash(fn_a, scope_a) == compute_ast_hash(fn_b, scope_b)
    assert compute_ast_hash(fn_a, scope_a) != compute_ast_hash(fn_body, scope_body)
    assert compute_ast_hash(fn_a, scope_a) != compute_ast_hash(fn_global, scope_global)

    assert compute_signature_hash(fn_a) == compute_signature_hash(fn_body)
    assert compute_signature_hash(fn_a) != compute_signature_hash(fn_sig)


def test_file_outline_nesting_privacy_and_docstring_modes() -> None:
    """Verify outline hierarchy, private symbol filtering, and docstring truncation modes."""
    code = (
        "def _hidden() -> None:\n"
        "    pass\n"
        "\n"
        "class Public:\n"
        '    """First summary line.\n'
        "\n"
        '    Detailed second paragraph.\n'
        '    """\n'
        "\n"
        "    def __init__(self) -> None:\n"
        "        self._secret = 1\n"
        "        self.ready = True\n"
        "\n"
        "    def _helper(self) -> int:\n"
        "        return 1\n"
    )
    doc = SourceDocument.from_text(code, path="outline_mod.py")

    full_outline = get_file_outline(doc, include_private=True, include_docstrings="full")
    assert [item.name for item in full_outline.items] == ["_hidden", "Public"]
    cls_item = full_outline.items[1]
    assert "Detailed second paragraph." in (cls_item.docstring or "")
    assert [c.name for c in cls_item.children] == ["__init__", "_secret", "ready", "_helper"]

    public_outline = get_file_outline(doc, include_private=False, include_docstrings="first_line")
    assert [item.name for item in public_outline.items] == ["Public"]
    pub_cls = public_outline.items[0]
    assert pub_cls.docstring == "First summary line."
    # Dunder `__init__` and public `ready` stay visible while `_secret` and `_helper` are hidden.
    assert [c.name for c in pub_cls.children] == ["__init__", "ready"]

    no_doc_outline = get_file_outline(doc, include_private=False, include_docstrings="none")
    assert no_doc_outline.items[0].docstring is None


def test_slice_symbol_context_and_collapsed_class_methods() -> None:
    """Verify line-numbered slicing filters relevant context imports and folds class bodies."""
    code = (
        "import json\n"
        "import os\n"
        "from pathlib import Path, PurePath\n"
        "\n"
        "class Pipeline:\n"
        "    def load(self, p: Path) -> dict:\n"
        "        self.root = p\n"
        "        return json.loads(p.read_text())\n"
        "\n"
        "    def env(self) -> str:\n"
        '        return os.getenv("HOME", "")\n'
        "\n"
        "class Mirror:\n"
        "    def load(self) -> None:\n"
        "        pass\n"
    )
    doc = SourceDocument.from_text(code, path="pipe.py")

    method_slice = slice_symbol(doc, "Pipeline.load")
    assert method_slice.context_imports == ["import json", "from pathlib import Path"]
    assert method_slice.referenced_fields == ["self.root"]
    assert "6 |     def load(self, p: Path) -> dict:" in method_slice.source
    assert "8 |         return json.loads(p.read_text())" in method_slice.source

    collapsed = slice_symbol(doc, "Pipeline", collapse_class_methods=True)
    assert " 5 | class Pipeline:" in collapsed.source
    assert "10 |     def env(self) -> str:" in collapsed.source
    assert "...  # L7-8" in collapsed.source
    assert "...  # L11-11" in collapsed.source
    assert len(collapsed.collapsed_methods) == 2
    assert collapsed.collapsed_methods[0].startswith("def load(self, p: Path) -> dict:  # L6-8")

    expanded = slice_symbol(doc, "Pipeline", collapse_class_methods=False)
    assert expanded.collapsed_methods == []
    assert "return json.loads(p.read_text())" in expanded.source

    with pytest.raises(ValueError):
        slice_symbol(doc, "load")
    with pytest.raises(LookupError):
        slice_symbol(doc, "DoesNotExist")


def test_external_contracts_stdlib_and_pydantic() -> None:
    """Verify `resolve_module_source` and `read_external_contract` on stdlib and `pydantic`."""
    dc_path = resolve_module_source("dataclasses")
    dc_contract = read_external_contract(dc_path, "dataclass", module_name="dataclasses")
    assert dc_contract.kind is SymbolKind.FUNCTION
    assert dc_contract.signature.startswith("def dataclass(")

    pathlib_contract = read_external_contract("pathlib", "Path")
    assert pathlib_contract.kind is SymbolKind.CLASS
    assert pathlib_contract.signature.startswith("class Path(")
    assert len(pathlib_contract.members) > 5

    pydantic_path = resolve_module_source("pydantic")
    bm_contract = read_external_contract(pydantic_path, "BaseModel", module_name="pydantic")
    assert bm_contract.kind is SymbolKind.CLASS
    assert "BaseModel" in bm_contract.signature
    assert any(m.startswith("def model_dump(") for m in bm_contract.members)

    with pytest.raises(LookupError):
        resolve_module_source("nonexistent_module_xyz_123")
    with pytest.raises(LookupError):
        read_external_contract(pydantic_path, "NoSuchSymbolXyz")


def test_ast_hash_closures_nonlocal_and_default_args() -> None:
    """Verify `ast_hash` stays rename-invariant across forward closures and `nonlocal`."""
    src_a = (
        "def outer(seed: int) -> int:\n"
        "    def reader(offset: int = seed) -> int:\n"
        "        nonlocal total\n"
        "        total += late_factor + offset\n"
        "        return total\n"
        "    total = 0\n"
        "    late_factor = seed * 2\n"
        "    return reader()\n"
    )
    src_b = (
        "def compute(base: int) -> int:\n"
        "    def step(delta: int = base) -> int:\n"
        "        nonlocal acc\n"
        "        acc += mult + delta\n"
        "        return acc\n"
        "    acc = 0\n"
        "    mult = base * 2\n"
        "    return step()\n"
    )
    src_diff_default = src_a.replace("offset: int = seed", "offset: int = 1")

    parsed_a = parse_source(SourceDocument.from_text(src_a))
    parsed_b = parse_source(SourceDocument.from_text(src_b))
    parsed_diff = parse_source(SourceDocument.from_text(src_diff_default))

    fn_a = parsed_a.tree.body[0]
    fn_b = parsed_b.tree.body[0]
    fn_diff = parsed_diff.tree.body[0]
    hash_a = compute_ast_hash(fn_a, parsed_a.symtable.get_children()[0])
    hash_b = compute_ast_hash(fn_b, parsed_b.symtable.get_children()[0])
    hash_diff = compute_ast_hash(fn_diff, parsed_diff.symtable.get_children()[0])

    assert hash_a == hash_b
    assert hash_a != hash_diff


def test_extractor_dedups_fields_and_source_root_rules(tmp_path: Path) -> None:
    """Verify unique qualnames, `src` package guard, and unhashed `symbol_at_line`."""
    code = (
        "LIMIT = 1\n"
        "LIMIT = 2\n"
        "\n"
        "class Item:\n"
        "    name: str\n"
        "\n"
        "    def __init__(self, name: str) -> None:\n"
        "        self.name = name\n"
        "        self.name = name.strip()\n"
    )
    doc = SourceDocument.from_text(code, path="dup.py")
    result = extract_file(doc)
    qualnames = [sym.qualname for sym in result.symbols]
    assert len(qualnames) == len(set(qualnames))
    assert "dup.LIMIT" in qualnames
    assert "dup.Item.name" in qualnames

    at_line = symbol_at_line(doc, 4)
    assert at_line is not None
    assert at_line.ast_hash == ""
    assert at_line.signature_hash == ""

    pkg_src = tmp_path / "pkg_repo"
    (pkg_src / "src").mkdir(parents=True)
    (pkg_src / "src" / "__init__.py").write_text("", encoding="utf-8")
    real_pkg_mod = pkg_src / "src" / "core.py"
    real_pkg_mod.write_text("x = 1\n", encoding="utf-8")
    assert module_qualname_for_path(real_pkg_mod, pkg_src) == "src.core"

    lib_repo = tmp_path / "lib_repo"
    lib_mod = lib_repo / "lib" / "util.py"
    lib_mod.parent.mkdir(parents=True)
    lib_mod.write_text("x = 1\n", encoding="utf-8")
    assert module_qualname_for_path(lib_mod, lib_repo, source_roots=("lib",)) == "util"


def test_slicer_edge_cases_and_aliased_reexports(tmp_path: Path) -> None:
    """Verify blank docstrings, 2-space indents, same-line vars, and aliased re-exports."""
    code = (
        "def blank_doc() -> None:\n"
        '  """   """\n'
        "  pass\n"
        "\n"
        "class Compact:\n"
        "  def act(self) -> int:\n"
        "    return 1\n"
        "\n"
        "a = 1; b = 2\n"
    )
    doc = SourceDocument.from_text(code, path="edge.py")
    outline = get_file_outline(doc, include_docstrings="first_line")
    assert outline.items[0].docstring is None

    compact_slice = slice_symbol(doc, "Compact", collapse_class_methods=True)
    assert compact_slice.source == (
        "5 | class Compact:\n6 |   def act(self) -> int:\n7 |     ...  # L7-7"
    )

    b_slice = slice_symbol(doc, "b")
    assert b_slice.qualname == "edge.b"
    assert b_slice.start_line == 9
    assert b_slice.source == "9 | a = 1; b = 2"

    pkg = tmp_path / "extpkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from ._impl import _Hidden as PublicApi\n", encoding="utf-8")
    (pkg / "_impl.py").write_text(
        "class Shadow:\n"
        "    def _Hidden(self) -> None:\n"
        "        pass\n"
        "\n"
        "def _Hidden(flag: bool) -> int:\n"
        '    """Real top-level helper."""\n'
        "    return int(flag)\n",
        encoding="utf-8",
    )
    contract = read_external_contract(pkg / "__init__.py", "PublicApi", module_name="extpkg")
    assert contract.symbol == "PublicApi"
    assert contract.kind is SymbolKind.FUNCTION
    assert contract.signature == "def _Hidden(flag: bool) -> int:"
    assert contract.docstring == "Real top-level helper."
