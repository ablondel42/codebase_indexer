"""Integration tests for two-pass AST + ty indexing and the `cbi` CLI."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from core.cli import main as cli_main
from core.indexer import FileIndexResult, _resolve_module_root, index_file, index_workspace
from core.lsp import TyLspClient
from core.models import EdgeKind, SymbolKind


def _build_sample_workspace(root: Path) -> tuple[Path, Path]:
    """Create a multi-file Python package under `root` exercising workspace and external edges."""
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    base_py = pkg / "base.py"
    base_py.write_text(
        "class Config:\n"
        "    timeout: int = 10\n"
        "\n"
        "    def reset(self) -> None:\n"
        "        self.timeout = 0\n"
        "\n"
        "class Base:\n"
        "    def run(self) -> int:\n"
        "        return 1\n"
        "\n"
        "def helper(n: int) -> int:\n"
        "    return n + 1\n",
        encoding="utf-8",
    )
    app_py = pkg / "app.py"
    app_py.write_text(
        "import json\n"
        "from collections.abc import Callable\n"
        "from pathlib import Path\n"
        "from pydantic import BaseModel\n"
        "from pkg.base import Base, Config, helper\n"
        "\n"
        "class Item(BaseModel):\n"
        '    """Typed data item."""\n'
        "    name: str\n"
        "\n"
        "class Child(Base):\n"
        "    def __init__(self, cfg: Config) -> None:\n"
        "        self.cfg = cfg\n"
        "        self.items: list[int] = []\n"
        "\n"
        "    def _secret(self) -> None:\n"
        "        pass\n"
        "\n"
        "    def work(self, p: Path, raw: str, fn: Callable[[int], int]) -> int:\n"
        "        data = json.loads(raw)\n"
        "        if not data:\n"
        "            err = ValueError('bad')\n"
        "            raise err\n"
        "        self.cfg.timeout = 30\n"
        "        self.cfg.reset()\n"
        "        self.items.append(1)\n"
        "        alias = helper\n"
        "        total = alias(self.run())\n"
        "        total += fn(2)\n"
        "        try:\n"
        "            return total\n"
        "        except KeyError:\n"
        "            return 0\n",
        encoding="utf-8",
    )
    return base_py, app_py


def _edge_triples(res: FileIndexResult) -> set[tuple[str, EdgeKind, str, bool]]:
    """Summarize edges as `(source_qualname, kind, target_qualname, resolved)` tuples."""
    return {
        (edge.source_qualname, edge.kind, edge.target_qualname, edge.resolved)
        for edge in res.edges
    }


def _find_edge_matches(
    edges: set[tuple[str, EdgeKind, str, bool]],
    predicate: Callable[[tuple[str, EdgeKind, str, bool]], bool],
) -> set[tuple[str, EdgeKind, str, bool]]:
    """Filter summarized edge tuples matching `predicate`."""
    return {entry for entry in edges if predicate(entry)}


def test_index_file_and_workspace_pass1_standalone(tmp_path: Path) -> None:
    """Verify Pass 1 indexing without ty extracts symbols and leaves runtime edges unresolved."""
    _, app_py = _build_sample_workspace(tmp_path)

    single = index_file(app_py, tmp_path, lsp_client=None)
    assert single.module_qualname == "pkg.app"
    assert single.file_path == str(app_py.resolve())
    assert len(single.sha256) == 64

    symbol_kinds = {sym.qualname: sym.kind for sym in single.symbols}
    assert symbol_kinds["pkg.app"] is SymbolKind.MODULE
    assert symbol_kinds["pkg.app.Item"] is SymbolKind.CLASS
    assert symbol_kinds["pkg.app.Item.name"] is SymbolKind.FIELD
    assert symbol_kinds["pkg.app.Child.cfg"] is SymbolKind.FIELD
    assert symbol_kinds["pkg.app.Child.work"] is SymbolKind.METHOD

    edges = _edge_triples(single)
    assert ("pkg.app", EdgeKind.IMPORTS, "pkg.base.Base", True) in edges
    assert ("pkg.app.Item", EdgeKind.INHERITS, "pydantic.BaseModel", False) in edges
    assert ("pkg.app.Child.work", EdgeKind.CALLS, "json.loads", False) in edges
    assert ("pkg.app.Child.work", EdgeKind.CATCHES, "builtins.KeyError", False) not in edges
    assert ("pkg.app.Child.work", EdgeKind.CATCHES, "KeyError", False) in edges
    assert all(
        resolved is (kind is EdgeKind.IMPORTS)
        for _, kind, _, resolved in edges
    )

    workspace_results = index_workspace(tmp_path, lsp_client=None)
    assert [res.module_qualname for res in workspace_results] == [
        "pkg",
        "pkg.app",
        "pkg.base",
    ]


def test_index_file_pass2_with_real_ty(tmp_path: Path) -> None:
    """Verify Pass 2 real ty resolution for workspace, stdlib, builtins, and external libs."""
    _, app_py = _build_sample_workspace(tmp_path)

    with TyLspClient(tmp_path, diagnostic_mode="off") as client:
        indexed = index_file(app_py, tmp_path, lsp_client=client)

    edges = _edge_triples(indexed)

    expected_resolved = {
        ("pkg.app.Item", EdgeKind.INHERITS, "pydantic.main.BaseModel", True),
        ("pkg.app.Item", EdgeKind.TYPE, "builtins.str", True),
        ("pkg.app.Child", EdgeKind.INHERITS, "pkg.base.Base", True),
        ("pkg.app.Child.__init__", EdgeKind.MUTATES, "pkg.app.Child.cfg", True),
        ("pkg.app.Child.__init__", EdgeKind.TYPE, "pkg.base.Config", True),
        ("pkg.app.Child.__init__", EdgeKind.TYPE, "builtins.int", True),
        ("pkg.app.Child.work", EdgeKind.TYPE, "pathlib.Path", True),
        ("pkg.app.Child.work", EdgeKind.TYPE, "builtins.str", True),
        ("pkg.app.Child.work", EdgeKind.TYPE, "builtins.int", True),
        ("pkg.app.Child.work", EdgeKind.CALLS, "json.loads", True),
        ("pkg.app.Child.work", EdgeKind.RAISES, "builtins.ValueError", True),
        ("pkg.app.Child.work", EdgeKind.MUTATES, "pkg.base.Config.timeout", True),
        ("pkg.app.Child.work", EdgeKind.CALLS, "pkg.base.Config.reset", True),
        ("pkg.app.Child.work", EdgeKind.CALLS, "builtins.list.append", True),
        ("pkg.app.Child.work", EdgeKind.CALLS, "pkg.base.helper", True),
        ("pkg.app.Child.work", EdgeKind.CALLS, "pkg.base.Base.run", True),
        ("pkg.app.Child.work", EdgeKind.CATCHES, "builtins.KeyError", True),
    }
    assert expected_resolved.issubset(edges)

    # Guard against false self-resolution for local callable alias `alias` and parameter `fn`,
    # and ensure local `total += ...` does not resolve to `MUTATES builtins.int`.
    assert ("pkg.app.Child.work", EdgeKind.CALLS, "pkg.app.Child.work", True) not in edges
    assert ("pkg.app.Child.work", EdgeKind.CALLS, "fn", False) in edges
    assert ("pkg.app.Child.work", EdgeKind.MUTATES, "total", False) in edges
    assert ("pkg.app.Child.work", EdgeKind.MUTATES, "builtins.int", True) not in edges
    assert _find_edge_matches(
        edges,
        lambda e: e[1] is EdgeKind.INHERITS and e[3],
    ) == {
        ("pkg.app.Item", EdgeKind.INHERITS, "pydantic.main.BaseModel", True),
        ("pkg.app.Child", EdgeKind.INHERITS, "pkg.base.Base", True),
    }


def test_index_workspace_pass2_src_layout_with_real_ty(tmp_path: Path) -> None:
    """Verify Pass 2 workspace indexing handles `src/` layout without `src/__init__.py`."""
    pkg = tmp_path / "src" / "mylib"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "core.py").write_text(
        "class Engine:\n"
        "    def start(self) -> int:\n"
        "        return 42\n",
        encoding="utf-8",
    )
    (pkg / "runner.py").write_text(
        "import types\n"
        "from mylib import core\n"
        "from mylib.core import Engine\n"
        "\n"
        "def boot(engine: Engine, mod: types.ModuleType = core) -> int:\n"
        "    return engine.start()\n",
        encoding="utf-8",
    )

    with TyLspClient(tmp_path, diagnostic_mode="off") as client:
        results = index_workspace(tmp_path, lsp_client=client)

    assert [res.module_qualname for res in results] == [
        "mylib",
        "mylib.core",
        "mylib.runner",
    ]
    runner = results[2]
    edges = _edge_triples(runner)
    assert ("mylib.runner.boot", EdgeKind.TYPE, "mylib.core.Engine", True) in edges
    assert ("mylib.runner.boot", EdgeKind.TYPE, "types.ModuleType", True) in edges
    assert ("mylib.runner.boot", EdgeKind.CALLS, "mylib.core.Engine.start", True) in edges


def test_cli_index_outline_and_read(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise `index`, `outline`, and `read` CLI commands in text and JSON modes."""
    _, app_py = _build_sample_workspace(tmp_path)

    assert cli_main(["index", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [entry["module_qualname"] for entry in payload] == ["pkg", "pkg.app", "pkg.base"]

    assert cli_main(["index", str(app_py), "--workspace", str(tmp_path), "--lsp", "--json"]) == 0
    lsp_payload = json.loads(capsys.readouterr().out)
    assert len(lsp_payload) == 1
    assert any(
        edge["kind"] == "calls"
        and edge["target_qualname"] == "pkg.base.helper"
        and edge["resolved"] is True
        for edge in lsp_payload[0]["edges"]
    )

    assert cli_main(["index", str(app_py), "--workspace", str(tmp_path)]) == 0
    text_index = capsys.readouterr().out
    assert "pkg.app:" in text_index
    assert "Total: 1 files" in text_index

    assert (
        cli_main(
            [
                "outline",
                str(app_py),
                "--workspace",
                str(tmp_path),
                "--no-private",
                "--json",
            ]
        )
        == 0
    )
    outline_json = json.loads(capsys.readouterr().out)
    assert outline_json["module_qualname"] == "pkg.app"
    child_entry = next(item for item in outline_json["items"] if item["name"] == "Child")
    child_methods = {child["name"] for child in child_entry["children"]}
    assert "__init__" in child_methods
    assert "work" in child_methods
    assert "_secret" not in child_methods

    assert cli_main(["outline", str(app_py), "--workspace", str(tmp_path)]) == 0
    outline_text = capsys.readouterr().out
    assert "pkg.app" in outline_text
    assert "Typed data item." in outline_text

    assert (
        cli_main(["read", str(app_py), "Child.work", "--workspace", str(tmp_path), "--json"])
        == 0
    )
    read_json = json.loads(capsys.readouterr().out)
    assert read_json["qualname"] == "pkg.app.Child.work"
    assert "self.cfg" in read_json["referenced_fields"]

    assert cli_main(["read", str(app_py), "Child", "--workspace", str(tmp_path)]) == 0
    read_text = capsys.readouterr().out
    assert "# pkg.app.Child (class," in read_text
    assert "...  # L" in read_text

    assert cli_main(["read", str(app_py), "DoesNotExist", "--workspace", str(tmp_path)]) == 1
    assert "error:" in capsys.readouterr().err

    assert cli_main(["index", str(tmp_path / "missing.py")]) == 1
    assert "error:" in capsys.readouterr().err


def test_workspace_local_venv_resolves_to_site_packages_not_workspace(tmp_path: Path) -> None:
    """Verify external packages inside a repo-local venv do not resolve under workspace_root."""
    resolved_tmp = tmp_path.resolve()
    venv_site = resolved_tmp / "venv" / "lib" / "python3.13" / "site-packages"
    custom_site = resolved_tmp / "custom_env" / "lib" / "python3.13" / "site-packages"
    venv_mod = venv_site / "extpkg" / "mod.py"
    custom_mod = custom_site / "extpkg" / "mod.py"
    ws_stdlib_helper = resolved_tmp / "stdlib" / "helper.py"

    assert _resolve_module_root(venv_mod, resolved_tmp, ()) == venv_site
    assert _resolve_module_root(custom_mod, resolved_tmp, ()) == custom_site
    assert _resolve_module_root(ws_stdlib_helper, resolved_tmp, ()) == resolved_tmp

    repo_root = Path(__file__).resolve().parent.parent
    models_py = repo_root / "src" / "core" / "models.py"
    with TyLspClient(repo_root, diagnostic_mode="off") as client:
        indexed = index_file(models_py, repo_root, lsp_client=client)

    edges = _edge_triples(indexed)
    assert ("core.models.SymbolNode", EdgeKind.INHERITS, "pydantic.main.BaseModel", True) in edges
    assert not any(edge.target_qualname.startswith("venv.") for edge in indexed.edges)
