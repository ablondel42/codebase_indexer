"""Unit tests for Phase 1 models and shared UTF-8 source/token/AST frontend."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.models import Edge, EdgeKind, OutlineItem, SymbolKind, SymbolNode
from core.source import SourceDocument, discover_python_files, locate_token, parse_source


def test_phase1_enums_and_from_attributes_models() -> None:
    """Verify exact Phase 1 enum member sets, ORM attribute hydration, and nested outlines."""
    assert [kind.value for kind in SymbolKind] == [
        "module",
        "class",
        "function",
        "async_function",
        "method",
        "async_method",
        "field",
        "variable",
    ]
    assert [kind.value for kind in EdgeKind] == [
        "imports",
        "inherits",
        "calls",
        "type",
        "raises",
        "catches",
        "mutates",
    ]

    row = SimpleNamespace(
        qualname="pkg.mod.Worker",
        name="Worker",
        kind="class",
        file_path="pkg/mod.py",
        start_line=1,
        end_line=10,
        start_col=0,
        end_col=14,
        signature="class Worker:",
        docstring="Runs jobs.",
        ast_hash="0123456789abcdef",
        signature_hash="fedcba9876543210",
        parent_qualname="pkg.mod",
        return_type=None,
        decorators=[],
    )
    node = SymbolNode.model_validate(row)
    assert node.kind is SymbolKind.CLASS
    assert node.parent_qualname == "pkg.mod"

    edge_row = SimpleNamespace(
        source_qualname="pkg.mod.run",
        target_qualname="pkg.mod.Worker",
        kind="calls",
        file_path="pkg/mod.py",
        line=12,
        col=4,
        resolved=True,
    )
    edge = Edge.model_validate(edge_row)
    assert edge.kind is EdgeKind.CALLS
    assert edge.resolved is True

    nested = OutlineItem(
        qualname="pkg.mod.Worker",
        name="Worker",
        kind=SymbolKind.CLASS,
        start_line=1,
        end_line=5,
        children=[
            OutlineItem(
                qualname="pkg.mod.Worker.step",
                name="step",
                kind=SymbolKind.ASYNC_METHOD,
                start_line=2,
                end_line=5,
            )
        ],
    )
    assert nested.children[0].kind is SymbolKind.ASYNC_METHOD


def test_multibyte_utf8_columns_match_ast_offsets() -> None:
    """Verify UTF-8 byte columns match Python AST `col_offset` across LF and CRLF lines."""
    text = 'label = "🚀 café"; café_count = 42\r\ncafé_total = café_count + 1\r\n'
    doc = SourceDocument.from_text(text)
    parsed = parse_source(doc)

    # AST emits 1-based lineno and 0-based UTF-8 col_offset.
    first_stmt = parsed.tree.body[0]
    second_stmt = parsed.tree.body[1]
    second_line_stmt = parsed.tree.body[2]
    assert isinstance(first_stmt, ast.Assign)
    assert isinstance(second_stmt, ast.Assign)
    assert isinstance(second_line_stmt, ast.Assign)
    target_node = second_stmt.targets[0]

    # Char index of "café_count" on line 1 is 18, while UTF-8 byte col is 22 ("🚀"=+3, "é"=+1).
    line1 = doc.lines[0]
    char_col = line1.index("café_count")
    assert char_col == 18
    assert doc.char_col_to_utf8_col(1, char_col) == target_node.col_offset == 22
    assert doc.lines == ('label = "🚀 café"; café_count = 42', "café_total = café_count + 1")
    assert second_line_stmt.lineno == 2


def test_parse_source_includes_type_comments_and_symtable() -> None:
    """Verify shared bundle preserves Python 2/3 type comments and populates symtable."""
    code = (
        "def compute(item, scale):\n"
        "    result = item * scale  # type: int\n"
        "    return result\n"
    )
    doc = SourceDocument.from_text(code, path="example.py")
    parsed = parse_source(doc)

    fn_node = parsed.tree.body[0]
    assert isinstance(fn_node, ast.FunctionDef)
    assign_node = fn_node.body[0]
    assert isinstance(assign_node, ast.Assign)
    assert assign_node.type_comment == "int"

    children = parsed.symtable.get_children()
    assert len(children) == 1
    fn_scope = children[0]
    assert fn_scope.get_name() == "compute"
    assert fn_scope.lookup("item").is_parameter()
    assert fn_scope.lookup("result").is_local()


def test_parse_source_raises_syntax_error_and_bounds_checks() -> None:
    """Verify invalid syntax and out-of-range coordinates fail loudly."""
    bad = SourceDocument.from_text("def broken(:\n")
    with pytest.raises(SyntaxError):
        parse_source(bad)

    empty = SourceDocument.from_text("")
    assert len(empty.lines) == 0
    assert empty.char_col_to_utf8_col(1, 0) == 0
    with pytest.raises(IndexError):
        empty.char_col_to_utf8_col(2, 0)

    one_line = SourceDocument.from_text("abc = 1\n")
    with pytest.raises(ValueError):
        one_line.char_col_to_utf8_col(1, 99)


def test_locate_token_snaps_utf8_and_ignores_comments_or_strings() -> None:
    """Verify `locate_token` snaps dotted names to attributes and skips strings/comments."""
    code = (
        'title = "🚀 café"\n'
        '# client.café_fetch should be ignored in comments\n'
        'literal = "client.café_fetch"\n'
        'tag = "🚀"; res = client . café_fetch(x)\n'
        'res2 = other.café_fetch(y)\n'
    )
    doc = SourceDocument.from_text(code)
    parsed = parse_source(doc)

    # Multi-byte emoji before expression on line 4 ("tag = \"🚀\"; res = client . ").
    line4 = doc.lines[3]
    expected_col = len(line4[: line4.index("café_fetch")].encode("utf-8"))
    # Even with spaces around '.', token sequence matches "client.café_fetch" and snaps to attr.
    assert locate_token(parsed, "client.café_fetch") == (4, expected_col)
    assert locate_token(doc, "res2", line=5) == (5, 0)

    # Same symbol on wrong line raises LookupError rather than returning another line's match.
    with pytest.raises(LookupError):
        locate_token(parsed, "client.café_fetch", line=2)
    with pytest.raises(LookupError):
        locate_token(parsed, "nonexistent_symbol")
    with pytest.raises(ValueError):
        locate_token(parsed, "   # only comment\n")
    with pytest.raises(ValueError):
        locate_token(parsed, "x", line=0)


def test_discover_python_files_exclusions(tmp_path: Path) -> None:
    """Verify workspace discovery includes `.py`/`.pyi` and prunes excluded trees."""
    kept = [
        tmp_path / "src" / "core" / "mod.py",
        tmp_path / "src" / "core" / "mod.pyi",
        tmp_path / "tests" / "test_ok.py",
    ]
    ignored = [
        tmp_path / "venv" / "lib" / "site.py",
        tmp_path / ".venv" / "lib" / "site.py",
        tmp_path / "node_modules" / "pkg" / "gen.py",
        tmp_path / "src" / "ui" / "script.py",
        tmp_path / "__pycache__" / "mod.py",
        tmp_path / "tests" / "fixtures" / "sample.py",
        tmp_path / ".git" / "hooks" / "pre.py",
        tmp_path / ".cbi" / "scratch.py",
        tmp_path / ".agents" / "helper.py",
        tmp_path / "src" / "pkg.egg-info" / "top.py",
        tmp_path / "README.md",
    ]
    for path in [*kept, *ignored]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n", encoding="utf-8")

    with_stubs = discover_python_files(tmp_path, include_stubs=True)
    assert with_stubs == sorted(p.resolve() for p in kept)

    without_stubs = discover_python_files(tmp_path, include_stubs=False)
    assert without_stubs == sorted(p.resolve() for p in kept if p.suffix == ".py")

    disk_doc = SourceDocument.from_path(kept[0])
    assert disk_doc.path == kept[0].resolve()
    assert disk_doc.text == "x = 1\n"
    assert len(disk_doc.sha256) == 64

    with pytest.raises(FileNotFoundError):
        discover_python_files(tmp_path / "does_not_exist")
