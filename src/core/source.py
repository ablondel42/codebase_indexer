"""Shared UTF-8 source loading, token/AST/symtable parsing, and token location."""

from __future__ import annotations

import ast
import hashlib
import io
import os
import symtable
import tokenize
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

EXCLUDED_DIRS: frozenset[str] = frozenset(
    {"venv", ".venv", "node_modules", "__pycache__", ".git", ".cbi", ".agents"}
)
EXCLUDED_REL_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("src", "ui"),
    ("tests", "fixtures"),
)
PYTHON_SUFFIXES: frozenset[str] = frozenset({".py", ".pyi"})
_IGNORED_TOKENS: frozenset[int] = frozenset(
    {
        tokenize.ENCODING,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENDMARKER,
        tokenize.COMMENT,
    }
)


def _is_excluded_rel(
    rel_parts: tuple[str, ...],
    excluded_dirs: Collection[str],
    excluded_prefixes: Collection[tuple[str, ...]],
) -> bool:
    """Return True if relative path parts match any excluded prefix or directory."""
    if not rel_parts:
        return False
    if any(part in excluded_dirs or part.endswith(".egg-info") for part in rel_parts):
        return True
    return any(rel_parts[: len(prefix)] == prefix for prefix in excluded_prefixes)


def discover_python_files(
    root: Path,
    *,
    include_stubs: bool = True,
    excluded_dirs: Collection[str] = EXCLUDED_DIRS,
    excluded_prefixes: Collection[tuple[str, ...]] = EXCLUDED_REL_PREFIXES,
) -> list[Path]:
    """Return sorted workspace `.py` (and optional `.pyi`) paths under `root`."""
    resolved_root = root.resolve()
    if not resolved_root.exists():
        raise FileNotFoundError(resolved_root)
    allowed_suffixes = PYTHON_SUFFIXES if include_stubs else frozenset({".py"})
    if resolved_root.is_file():
        return [resolved_root] if resolved_root.suffix in allowed_suffixes else []

    discovered: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(resolved_root):
        rel_dir = Path(dirpath).relative_to(resolved_root)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not _is_excluded_rel((*rel_dir.parts, d), excluded_dirs, excluded_prefixes)
        )
        for name in filenames:
            candidate = Path(dirpath) / name
            if candidate.suffix in allowed_suffixes:
                discovered.append(candidate)
    return sorted(discovered)


def _tokenize_text(text: str) -> tuple[tokenize.TokenInfo, ...]:
    """Tokenize Python source text into an immutable tuple of `TokenInfo`."""
    return tuple(tokenize.generate_tokens(io.StringIO(text).readline))


def _filter_tokens(
    tokens: tuple[tokenize.TokenInfo, ...],
) -> tuple[tokenize.TokenInfo, ...]:
    """Strip layout, comment, and stream-delimiter tokens for span matching."""
    return tuple(tok for tok in tokens if tok.type not in _IGNORED_TOKENS)


@dataclass(frozen=True)
class SourceDocument:
    """Immutable UTF-8 Python document with line indexing and SHA-256 checksum."""

    path: Path
    raw_bytes: bytes
    text: str
    lines: tuple[str, ...]
    sha256: str

    @classmethod
    def from_raw(cls, raw_bytes: bytes, path: Path | str) -> SourceDocument:
        """Build a `SourceDocument` from UTF-8 bytes and a normalized path."""
        text = raw_bytes.decode("utf-8")
        lines = tuple(
            raw.decode("utf-8").rstrip("\r\n") for raw in raw_bytes.splitlines(keepends=True)
        )
        digest = hashlib.sha256(raw_bytes).hexdigest()
        return cls(
            path=Path(path),
            raw_bytes=raw_bytes,
            text=text,
            lines=lines,
            sha256=digest,
        )

    @classmethod
    def from_path(cls, path: Path) -> SourceDocument:
        """Read a UTF-8 file from disk into a `SourceDocument`."""
        resolved = path.resolve()
        return cls.from_raw(resolved.read_bytes(), resolved)

    @classmethod
    def from_text(cls, text: str, path: Path | str = "<memory>") -> SourceDocument:
        """Encode in-memory text as UTF-8 into a `SourceDocument`."""
        return cls.from_raw(text.encode("utf-8"), path)

    def _line_text(self, line: int) -> str:
        """Return text of a 1-based line, validating bounds."""
        if line < 1 or line > len(self.lines):
            raise IndexError(f"Line {line} out of range (1..{len(self.lines)})")
        return self.lines[line - 1]

    def char_col_to_utf8_col(self, line: int, char_col: int) -> int:
        """Convert a 1-based line and 0-based `str` char column to 0-based UTF-8 bytes."""
        if not self.lines and line == 1 and char_col == 0:
            return 0
        line_text = self._line_text(line)
        if char_col < 0 or char_col > len(line_text):
            raise ValueError(
                f"Char column {char_col} out of range (0..{len(line_text)}) on line {line}"
            )
        return len(line_text[:char_col].encode("utf-8"))


@dataclass(frozen=True)
class ParsedSource:
    """Bundled `SourceDocument`, `ast.Module`, raw tokens, and `symtable`."""

    document: SourceDocument
    tree: ast.Module
    tokens: tuple[tokenize.TokenInfo, ...]
    symtable: symtable.SymbolTable


def parse_source(doc: SourceDocument) -> ParsedSource:
    """Parse a `SourceDocument` once into its AST, token stream, and `symtable`."""
    filename = str(doc.path)
    tree = ast.parse(doc.raw_bytes, filename=filename, type_comments=True)
    tokens = _tokenize_text(doc.text)
    table = symtable.symtable(doc.text, filename, "exec")
    return ParsedSource(document=doc, tree=tree, tokens=tokens, symtable=table)


def ensure_parsed(source: SourceDocument | ParsedSource) -> ParsedSource:
    """Return `source` if already parsed, otherwise parse the `SourceDocument` once."""
    return source if isinstance(source, ParsedSource) else parse_source(source)


def locate_token(
    source: ParsedSource | SourceDocument,
    symbol_or_expr: str,
    line: int | None = None,
) -> tuple[int, int]:
    """Map `symbol_or_expr` (optional 1-based `line`) to 1-based line and UTF-8 byte col."""
    if line is not None and line < 1:
        raise ValueError(f"1-based line must be >= 1, got {line}")

    try:
        query_tokens = _filter_tokens(_tokenize_text(symbol_or_expr))
    except (tokenize.TokenError, IndentationError) as exc:
        raise ValueError(f"Invalid query expression {symbol_or_expr!r}: {exc}") from exc
    if not query_tokens:
        raise ValueError(f"Query {symbol_or_expr!r} contains no Python tokens")

    if isinstance(source, ParsedSource):
        doc = source.document
        doc_tokens = _filter_tokens(source.tokens)
    else:
        doc = source
        doc_tokens = _filter_tokens(_tokenize_text(doc.text))

    query_strings = tuple(tok.string for tok in query_tokens)
    span_len = len(query_strings)
    for idx in range(len(doc_tokens) - span_len + 1):
        window = doc_tokens[idx : idx + span_len]
        if tuple(tok.string for tok in window) != query_strings:
            continue
        name_tokens = [tok for tok in window if tok.type == tokenize.NAME]
        target = name_tokens[-1] if name_tokens else window[0]
        if line is not None and target.start[0] != line:
            continue
        tok_line, tok_char_col = target.start
        return (tok_line, doc.char_col_to_utf8_col(tok_line, tok_char_col))

    location_hint = f" on line {line}" if line is not None else ""
    raise LookupError(f"Could not locate {symbol_or_expr!r}{location_hint} in {doc.path}")
