"""Pure stdlib JSON-RPC stdio client for Astral's ty language server."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO, Any, Literal
from urllib.parse import unquote, urlparse

_STDERR_HISTORY_LINES = 100
_SHUTDOWN_TIMEOUT_S = 5.0
_TERMINATE_TIMEOUT_S = 2.0
_STDERR_JOIN_TIMEOUT_S = 1.0

_SEVERITY_NAMES: dict[int, str] = {
    1: "error",
    2: "warning",
    3: "information",
    4: "hint",
}


class LspError(RuntimeError):
    """Error raised when the ty language server returns a JSON-RPC error."""

    def __init__(self, method: str, error: dict[str, Any]) -> None:
        """Initialize the error with the LSP method name and JSON-RPC payload."""
        self.method = method
        raw_code = error.get("code")
        self.code: int | None = raw_code if isinstance(raw_code, int) else None
        self.data: Any = error.get("data")
        message = str(error.get("message", "Unknown LSP error"))
        super().__init__(f"LSP {method} failed ({self.code}): {message}")


def resolve_ty_binary() -> Path:
    """Resolve the active environment's ty binary or fall back to PATH."""
    # Do not resolve sys.executable before .parent, which escapes macOS venv symlinks.
    candidate = Path(sys.executable).parent.resolve() / "ty"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    found = shutil.which("ty")
    if found:
        return Path(found).resolve()
    raise FileNotFoundError(
        "Could not find executable 'ty' binary in active Python environment or PATH. "
        "Install it with 'uv pip install ty' or 'pip install ty'."
    )


def _path_to_uri(file_path: Path | str) -> str:
    """Convert a local filesystem path into a canonical file URI."""
    return Path(file_path).resolve().as_uri()


def _uri_to_path(uri: str) -> str:
    """Convert a file URI back into a decoded local filesystem path."""
    parsed = urlparse(uri)
    return unquote(parsed.path) if parsed.scheme == "file" else uri


def _lsp_position(line: int, col: int) -> dict[str, int]:
    """Convert 1-based line and 0-based UTF-8 byte column to 0-based LSP position."""
    if line < 1 or col < 0:
        raise ValueError(f"Expected 1-based line >= 1 and col >= 0, got line={line}, col={col}")
    return {"line": line - 1, "character": col}


def _text_doc_position(file_path: Path | str, line: int, col: int) -> dict[str, Any]:
    """Build an LSP `TextDocumentPositionParams` dict using 1-based line and UTF-8 col."""
    return {
        "textDocument": {"uri": _path_to_uri(file_path)},
        "position": _lsp_position(line, col),
    }


def _normalize_range(raw: dict[str, Any]) -> dict[str, int]:
    """Convert a 0-based LSP Range into 1-based lines and 0-based UTF-8 columns."""
    start = raw["start"]
    end = raw["end"]
    return {
        "start_line": int(start["line"]) + 1,
        "start_col": int(start["character"]),
        "end_line": int(end["line"]) + 1,
        "end_col": int(end["character"]),
    }


def _normalize_location(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize an LSP Location or LocationLink into path and 1-based range."""
    uri = raw.get("uri") or raw["targetUri"]
    rng = raw.get("range") or raw.get("targetSelectionRange") or raw["targetRange"]
    return {"file_path": _uri_to_path(str(uri)), **_normalize_range(rng)}


def _normalize_locations(result: Any) -> list[dict[str, Any]]:
    """Normalize a null, single, or list LSP location response."""
    if not result:
        return []
    if isinstance(result, dict):
        return [_normalize_location(result)]
    return [_normalize_location(item) for item in result]


def _normalize_hover_contents(contents: Any) -> str:
    """Extract plain or markdown text from an LSP Hover contents payload."""
    if isinstance(contents, str):
        return contents
    if isinstance(contents, dict):
        return str(contents.get("value", ""))
    if isinstance(contents, list):
        parts = [_normalize_hover_contents(part) for part in contents]
        return "\n\n".join(part for part in parts if part)
    return ""


def _normalize_call_item(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize an LSP CallHierarchyItem using its 1-based selectionRange."""
    return {
        "name": raw["name"],
        "detail": raw.get("detail"),
        "kind": raw.get("kind"),
        "file_path": _uri_to_path(str(raw["uri"])),
        **_normalize_range(raw["selectionRange"]),
    }


class TyLspClient:
    """Minimal synchronous stdio JSON-RPC client for Astral's ty language server."""

    def __init__(
        self,
        workspace_root: Path | str,
        *,
        diagnostic_mode: Literal["off", "openFilesOnly"] = "openFilesOnly",
        python_path: Path | str | None = None,
        ty_binary: Path | str | None = None,
    ) -> None:
        """Configure a ty LSP client rooted at workspace_root without starting it."""
        self.workspace_root = Path(workspace_root).resolve()
        self.diagnostic_mode = diagnostic_mode
        self.python_path = str(Path(python_path)) if python_path is not None else sys.executable
        self.ty_binary = Path(ty_binary) if ty_binary is not None else resolve_ty_binary()
        self.position_encoding: str = ""
        self._proc: subprocess.Popen[bytes] | None = None
        self._next_id: int = 0
        self._open_docs: dict[str, tuple[int, str]] = {}
        self._stderr_lines: deque[str] = deque(maxlen=_STDERR_HISTORY_LINES)
        self._stderr_thread: threading.Thread | None = None

    def __enter__(self) -> TyLspClient:
        """Start the ty server subprocess and complete the initialize handshake."""
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        """Shut down the ty server subprocess on context exit."""
        self.close()

    def start(self) -> dict[str, Any]:
        """Launch ty server, negotiate utf-8 encoding, and return initialize result."""
        if self._proc is not None:
            raise RuntimeError("TyLspClient is already started")

        proc = subprocess.Popen(
            [str(self.ty_binary), "server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(self.workspace_root),
        )
        self._proc = proc
        self._next_id = 0
        self._open_docs.clear()
        self._stderr_lines.clear()
        if proc.stderr is not None:
            self._stderr_thread = threading.Thread(
                target=self._drain_stderr,
                args=(proc.stderr,),
                daemon=True,
            )
            self._stderr_thread.start()

        root_uri = self.workspace_root.as_uri()
        init_params: dict[str, Any] = {
            "processId": os.getpid(),
            "rootUri": root_uri,
            "workspaceFolders": [{"uri": root_uri, "name": self.workspace_root.name}],
            "capabilities": {
                "general": {"positionEncodings": ["utf-8"]},
                "textDocument": {
                    "diagnostic": {"dynamicRegistration": False},
                    "hover": {"contentFormat": ["markdown", "plaintext"]},
                    "definition": {"linkSupport": False},
                    "typeDefinition": {"linkSupport": False},
                    "callHierarchy": {"dynamicRegistration": False},
                },
            },
            "initializationOptions": {
                "diagnosticMode": self.diagnostic_mode,
                "configuration": {
                    "environment": {
                        "python": self.python_path,
                        "root": [str(self.workspace_root)],
                    }
                },
            },
        }

        try:
            init_result: dict[str, Any] = self._request("initialize", init_params)
            caps = init_result.get("capabilities", {})
            encoding = str(caps.get("positionEncoding", ""))
            if encoding != "utf-8":
                raise RuntimeError(
                    f"ty server negotiated unsupported positionEncoding={encoding!r}; "
                    "expected 'utf-8'."
                )
            self.position_encoding = encoding
            self._notify("initialized", {})
            return init_result
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Gracefully shut down the ty server subprocess and release its pipes."""
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    self._request("shutdown", None)
                    self._notify("exit", None)
                except (OSError, RuntimeError, ValueError):
                    pass
        finally:
            if proc.stdin is not None:
                with suppress(OSError):
                    proc.stdin.close()
            try:
                proc.wait(timeout=_SHUTDOWN_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=_TERMINATE_TIMEOUT_S)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if self._stderr_thread is not None:
                self._stderr_thread.join(timeout=_STDERR_JOIN_TIMEOUT_S)
                self._stderr_thread = None
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    with suppress(OSError):
                        stream.close()
            self._proc = None
            self._open_docs.clear()
            self.position_encoding = ""

    def _drain_stderr(self, stream: IO[bytes]) -> None:
        """Continuously drain server stderr lines so the pipe buffer never blocks."""
        for raw_line in iter(stream.readline, b""):
            text = raw_line.decode("utf-8", errors="replace").rstrip()
            if text:
                self._stderr_lines.append(text)

    def _recent_stderr(self) -> str:
        """Format recent stderr output from the ty server for error diagnostics."""
        return " | ".join(self._stderr_lines) if self._stderr_lines else "(no stderr output)"

    def _require_streams(self) -> tuple[IO[bytes], IO[bytes]]:
        """Return active stdin and stdout streams or raise if client is stopped."""
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("TyLspClient is not started")
        return self._proc.stdin, self._proc.stdout

    def _send(self, payload: dict[str, Any]) -> None:
        """Write a Content-Length framed JSON-RPC message to the ty server."""
        stdin, _ = self._require_streams()
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        stdin.write(header + body)
        stdin.flush()

    def _notify(self, method: str, params: Any) -> None:
        """Send a JSON-RPC notification without expecting a response."""
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _read_message(self) -> dict[str, Any] | None:
        """Read one Content-Length framed JSON-RPC message from stdout."""
        _, stdout = self._require_streams()
        headers: dict[str, str] = {}
        while True:
            line = stdout.readline()
            if not line:
                return None
            if line in (b"\r\n", b"\n"):
                break
            key, sep, value = line.decode("ascii").partition(":")
            if sep:
                headers[key.strip().lower()] = value.strip()

        raw_length = headers.get("content-length")
        if raw_length is None:
            raise RuntimeError("Malformed LSP frame missing Content-Length header")
        length = int(raw_length)
        body = stdout.read(length)
        if len(body) < length:
            raise RuntimeError(
                f"Truncated LSP message body (expected {length} bytes, got {len(body)})"
            )
        return json.loads(body.decode("utf-8"))

    def _request(self, method: str, params: Any) -> Any:
        """Send a JSON-RPC request and wait synchronously for its matching reply."""
        self._next_id += 1
        req_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})

        while True:
            msg = self._read_message()
            if msg is None:
                raise RuntimeError(
                    f"ty server exited unexpectedly while awaiting {method}: "
                    f"{self._recent_stderr()}"
                )
            if "method" in msg:
                if "id" in msg:
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                continue
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise LspError(method, msg["error"])
                if "result" in msg:
                    return msg["result"]

    def open_document(self, file_path: Path | str, text: str | None = None) -> str:
        """Open a file in the server's buffer via textDocument/didOpen."""
        path = Path(file_path).resolve()
        uri = path.as_uri()
        content = path.read_text(encoding="utf-8") if text is None else text
        if uri in self._open_docs:
            return self.change_document(path, content)
        self._open_docs[uri] = (1, content)
        self._notify(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": uri,
                    "languageId": "python",
                    "version": 1,
                    "text": content,
                }
            },
        )
        return uri

    def change_document(self, file_path: Path | str, text: str) -> str:
        """Replace a tracked document's buffer content via textDocument/didChange."""
        path = Path(file_path).resolve()
        uri = path.as_uri()
        previous = self._open_docs.get(uri)
        if previous is None:
            return self.open_document(path, text)
        version = previous[0] + 1
        self._open_docs[uri] = (version, text)
        self._notify(
            "textDocument/didChange",
            {
                "textDocument": {"uri": uri, "version": version},
                "contentChanges": [{"text": text}],
            },
        )
        return uri

    def close_document(self, file_path: Path | str) -> None:
        """Close a tracked document via textDocument/didClose if currently open."""
        uri = _path_to_uri(file_path)
        if uri not in self._open_docs:
            return
        self._open_docs.pop(uri)
        self._notify("textDocument/didClose", {"textDocument": {"uri": uri}})

    @contextmanager
    def virtual_document(self, file_path: Path | str, content: str) -> Generator[Path]:
        """Temporarily overlay unsaved content with guaranteed rollback on exit."""
        path = Path(file_path).resolve()
        uri = path.as_uri()
        previous = self._open_docs.get(uri)
        if previous is None:
            self.open_document(path, content)
            try:
                yield path
            finally:
                self.close_document(path)
        else:
            self.change_document(path, content)
            try:
                yield path
            finally:
                self.change_document(path, previous[1])

    def definition(self, file_path: Path | str, line: int, col: int) -> list[dict[str, Any]]:
        """Resolve go-to-definition locations for a 1-based line and UTF-8 column."""
        result = self._request("textDocument/definition", _text_doc_position(file_path, line, col))
        return _normalize_locations(result)

    def type_definition(self, file_path: Path | str, line: int, col: int) -> list[dict[str, Any]]:
        """Resolve go-to-type-definition locations for a 1-based line and UTF-8 col."""
        result = self._request(
            "textDocument/typeDefinition", _text_doc_position(file_path, line, col)
        )
        return _normalize_locations(result)

    def hover(self, file_path: Path | str, line: int, col: int) -> dict[str, Any] | None:
        """Fetch inferred type/documentation hover text at 1-based line and UTF-8 col."""
        result = self._request("textDocument/hover", _text_doc_position(file_path, line, col))
        if not result:
            return None
        raw_range = result.get("range")
        return {
            "contents": _normalize_hover_contents(result.get("contents")),
            "range": _normalize_range(raw_range) if raw_range else None,
        }

    def references(
        self,
        file_path: Path | str,
        line: int,
        col: int,
        *,
        include_declaration: bool = True,
    ) -> list[dict[str, Any]]:
        """Find reference locations across the workspace for a symbol position."""
        result = self._request(
            "textDocument/references",
            {
                **_text_doc_position(file_path, line, col),
                "context": {"includeDeclaration": include_declaration},
            },
        )
        return _normalize_locations(result)

    def call_hierarchy(
        self,
        file_path: Path | str,
        line: int,
        col: int,
        *,
        direction: Literal["incoming", "outgoing", "both"] = "both",
    ) -> dict[str, Any]:
        """Prepare call hierarchy and resolve incoming and/or outgoing calls."""
        prepared = self._request(
            "textDocument/prepareCallHierarchy", _text_doc_position(file_path, line, col)
        )
        if not prepared:
            return {"item": None, "incoming": [], "outgoing": []}

        raw_item = prepared[0]
        results: dict[str, list[dict[str, Any]]] = {"incoming": [], "outgoing": []}
        for key, rpc_method, item_field in (
            ("incoming", "callHierarchy/incomingCalls", "from"),
            ("outgoing", "callHierarchy/outgoingCalls", "to"),
        ):
            if direction not in (key, "both"):
                continue
            entries = self._request(rpc_method, {"item": raw_item}) or []
            results[key] = [
                {
                    **_normalize_call_item(entry[item_field]),
                    "call_sites": [_normalize_range(rng) for rng in entry.get("fromRanges", [])],
                }
                for entry in entries
            ]

        return {
            "item": _normalize_call_item(raw_item),
            "incoming": results["incoming"],
            "outgoing": results["outgoing"],
        }

    def diagnostics(self, file_path: Path | str) -> list[dict[str, Any]]:
        """Pull diagnostics for a file, opening/closing transiently if needed."""
        path = Path(file_path).resolve()
        uri = path.as_uri()
        was_open = uri in self._open_docs
        if not was_open:
            self.open_document(path)
        try:
            report = self._request("textDocument/diagnostic", {"textDocument": {"uri": uri}})
        finally:
            if not was_open:
                self.close_document(path)

        items = report.get("items", []) if isinstance(report, dict) else []
        return [
            {
                "file_path": str(path),
                "code": item.get("code"),
                "severity": _SEVERITY_NAMES.get(item.get("severity"), "unknown"),
                "message": str(item.get("message", "")),
                "source": item.get("source"),
                **_normalize_range(item["range"]),
            }
            for item in items
        ]

    def rename(
        self,
        file_path: Path | str,
        line: int,
        col: int,
        new_name: str,
    ) -> dict[str, list[dict[str, Any]]]:
        """Compute dry-run workspace text edits for renaming a symbol without disk writes."""
        result = self._request(
            "textDocument/rename",
            {**_text_doc_position(file_path, line, col), "newName": new_name},
        )
        if not result:
            return {}

        uri_edits: list[tuple[str, list[dict[str, Any]]]] = []
        raw_changes = result.get("changes")
        if isinstance(raw_changes, dict):
            uri_edits.extend((str(uri), edits) for uri, edits in raw_changes.items())

        raw_doc_changes = result.get("documentChanges")
        if isinstance(raw_doc_changes, list):
            uri_edits.extend(
                (str(change["textDocument"]["uri"]), change["edits"])
                for change in raw_doc_changes
                if "textDocument" in change and "edits" in change
            )

        edits_by_file: dict[str, list[dict[str, Any]]] = {}
        for uri, edits in uri_edits:
            edits_by_file.setdefault(_uri_to_path(uri), []).extend(
                {"new_text": str(edit.get("newText", "")), **_normalize_range(edit["range"])}
                for edit in edits
            )
        return edits_by_file
