"""Integration tests for core.lsp.client against Astral's real ty language server."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from core.lsp import TyLspClient, resolve_ty_binary

_GREETER_LINE = 4
_GREET_LINE = 7
_GREET_COL = 8
_RUN_LINE = 6
_RUN_COL = 4
_CALL_LINE = 8

_MODELS_SOURCE = '''"""Sample domain model module for LSP tests."""


class Greeter:
    """Greeting helper class."""

    def greet(self, name: str) -> str:
        """Build a greeting string."""
        return f"hi {name}"
'''

_APP_SOURCE = '''"""Application module calling Greeter across UTF-8 offsets."""

from models import Greeter


def run(g: Greeter) -> str:
    """Greet a user after multi-byte UTF-8 text."""
    label = "🚀 café"; return g.greet(label)
'''


def _utf8_col(line_text: str, token: str) -> int:
    """Return the 0-based UTF-8 byte offset of token within line_text."""
    return len(line_text[: line_text.index(token)].encode("utf-8"))


@pytest.fixture
def lsp_workspace(tmp_path: Path) -> tuple[Path, Path, Path, int, int]:
    """Create a minimal multi-file workspace and compute UTF-8 call offsets."""
    root = tmp_path.resolve()
    models_path = root / "models.py"
    app_path = root / "app.py"
    models_path.write_text(_MODELS_SOURCE, encoding="utf-8")
    app_path.write_text(_APP_SOURCE, encoding="utf-8")
    call_text = _APP_SOURCE.splitlines()[_CALL_LINE - 1]
    recv_col = _utf8_col(call_text, "g.greet")
    method_col = _utf8_col(call_text, "greet")
    assert method_col - call_text.index("greet") == 4
    return root, models_path, app_path, recv_col, method_col


def test_resolve_ty_binary_and_missing_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve active venv ty sibling without following symlinks and fail clearly if absent."""
    resolved = resolve_ty_binary()
    expected = Path(sys.executable).parent.resolve() / "ty"
    assert resolved == expected
    assert resolved.is_file()

    monkeypatch.setattr(sys, "executable", "/nonexistent/venv/bin/python")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(FileNotFoundError, match="Could not find executable 'ty' binary"):
        resolve_ty_binary()


def test_definition_type_definition_hover_and_utf8_coordinates(
    lsp_workspace: tuple[Path, Path, Path, int, int],
) -> None:
    """Verify UTF-8 encoding, coordinate validation, definition, typeDefinition, and hover."""
    root, models_path, app_path, recv_col, method_col = lsp_workspace

    with TyLspClient(root) as client:
        assert client.position_encoding == "utf-8"

        with pytest.raises(ValueError, match="1-based line"):
            client.definition(app_path, 0, 0)
        with pytest.raises(ValueError, match="col >= 0"):
            client.hover(app_path, 1, -1)

        defs = client.definition(app_path, _CALL_LINE, method_col)
        assert defs == [
            {
                "file_path": str(models_path),
                "start_line": _GREET_LINE,
                "start_col": _GREET_COL,
                "end_line": _GREET_LINE,
                "end_col": _GREET_COL + len("greet"),
            }
        ]

        type_defs = client.type_definition(app_path, _CALL_LINE, recv_col)
        assert type_defs == [
            {
                "file_path": str(models_path),
                "start_line": _GREETER_LINE,
                "start_col": 6,
                "end_line": _GREETER_LINE,
                "end_col": 6 + len("Greeter"),
            }
        ]

        hover_info = client.hover(app_path, _CALL_LINE, method_col)
        assert hover_info is not None
        assert "Greeter.greet" in hover_info["contents"]
        assert "-> str" in hover_info["contents"]
        assert hover_info["range"] == {
            "start_line": _CALL_LINE,
            "start_col": method_col,
            "end_line": _CALL_LINE,
            "end_col": method_col + len("greet"),
        }


def test_references_and_call_hierarchy(
    lsp_workspace: tuple[Path, Path, Path, int, int],
) -> None:
    """Verify cross-file references and incoming/outgoing call hierarchy resolution."""
    root, models_path, app_path, _, method_col = lsp_workspace

    with TyLspClient(root) as client:
        with_decl = client.references(
            models_path, _GREET_LINE, _GREET_COL, include_declaration=True
        )
        without_decl = client.references(
            models_path, _GREET_LINE, _GREET_COL, include_declaration=False
        )

        assert {(item["file_path"], item["start_line"]) for item in with_decl} == {
            (str(models_path), _GREET_LINE),
            (str(app_path), _CALL_LINE),
        }
        assert without_decl == [
            {
                "file_path": str(app_path),
                "start_line": _CALL_LINE,
                "start_col": method_col,
                "end_line": _CALL_LINE,
                "end_col": method_col + len("greet"),
            }
        ]

        greet_ch = client.call_hierarchy(models_path, _GREET_LINE, _GREET_COL, direction="incoming")
        assert greet_ch["item"] is not None
        assert greet_ch["item"]["name"] == "greet"
        assert len(greet_ch["incoming"]) == 1
        assert greet_ch["incoming"][0]["name"] == "run"
        assert greet_ch["incoming"][0]["file_path"] == str(app_path)
        assert greet_ch["incoming"][0]["call_sites"][0]["start_line"] == _CALL_LINE
        assert greet_ch["incoming"][0]["call_sites"][0]["start_col"] == method_col

        run_ch = client.call_hierarchy(app_path, _RUN_LINE, _RUN_COL, direction="outgoing")
        assert run_ch["item"] is not None
        assert run_ch["item"]["name"] == "run"
        assert len(run_ch["outgoing"]) == 1
        assert run_ch["outgoing"][0]["name"] == "greet"
        assert run_ch["outgoing"][0]["file_path"] == str(models_path)

        empty_ch = client.call_hierarchy(app_path, 1, 0)
        assert empty_ch == {"item": None, "incoming": [], "outgoing": []}


def test_virtual_document_diagnostics_and_didclose_rollback(
    lsp_workspace: tuple[Path, Path, Path, int, int],
) -> None:
    """Verify virtual_document diagnostics, exception-safe didClose rollback, and off mode."""
    root, _, app_path, _, _ = lsp_workspace
    broken_source = _APP_SOURCE + '\nbad: int = "wrong"\n'
    broken_line = broken_source.splitlines().index('bad: int = "wrong"') + 1

    with TyLspClient(root, diagnostic_mode="openFilesOnly") as client:
        assert client.diagnostics(app_path) == []

        with (
            pytest.raises(RuntimeError, match="abort after diagnostics"),
            client.virtual_document(app_path, broken_source),
        ):
            diags = client.diagnostics(app_path)
            assert len(diags) == 1
            assert diags[0]["code"] == "invalid-assignment"
            assert diags[0]["severity"] == "error"
            assert diags[0]["start_line"] == broken_line
            raise RuntimeError("abort after diagnostics")

        assert app_path.read_text(encoding="utf-8") == _APP_SOURCE
        assert client.diagnostics(app_path) == []

        client.open_document(app_path)
        with client.virtual_document(app_path, broken_source):
            assert len(client.diagnostics(app_path)) == 1
        assert client.diagnostics(app_path) == []
        client.close_document(app_path)

    with (
        TyLspClient(root, diagnostic_mode="off") as off_client,
        off_client.virtual_document(app_path, broken_source),
    ):
        assert off_client.diagnostics(app_path) == []


def test_rename_dry_run_across_files_without_mutating_disk(
    lsp_workspace: tuple[Path, Path, Path, int, int],
) -> None:
    """Verify textDocument/rename computes multi-file edits without modifying disk files."""
    root, models_path, app_path, _, method_col = lsp_workspace

    with TyLspClient(root) as client:
        edits = client.rename(models_path, _GREET_LINE, _GREET_COL, "welcome")

    assert edits == {
        str(models_path): [
            {
                "new_text": "welcome",
                "start_line": _GREET_LINE,
                "start_col": _GREET_COL,
                "end_line": _GREET_LINE,
                "end_col": _GREET_COL + len("greet"),
            }
        ],
        str(app_path): [
            {
                "new_text": "welcome",
                "start_line": _CALL_LINE,
                "start_col": method_col,
                "end_line": _CALL_LINE,
                "end_col": method_col + len("greet"),
            }
        ],
    }
    assert models_path.read_text(encoding="utf-8") == _MODELS_SOURCE
    assert app_path.read_text(encoding="utf-8") == _APP_SOURCE
