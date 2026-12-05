"""Phase 1 Pydantic contracts and enums for codebase indexing and MCP tools."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SymbolKind(StrEnum):
    """Canonical Python symbol categories tracked by the indexer."""

    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    ASYNC_FUNCTION = "async_function"
    METHOD = "method"
    ASYNC_METHOD = "async_method"
    FIELD = "field"
    VARIABLE = "variable"


class EdgeKind(StrEnum):
    """Directed relationship types connecting indexed symbols."""

    IMPORTS = "imports"
    INHERITS = "inherits"
    CALLS = "calls"
    TYPE = "type"
    RAISES = "raises"
    CATCHES = "catches"
    MUTATES = "mutates"


class SymbolNode(BaseModel):
    """Static definition metadata for a single extracted Python symbol."""

    model_config = ConfigDict(from_attributes=True)

    qualname: str
    name: str
    kind: SymbolKind
    file_path: str
    start_line: int
    end_line: int
    start_col: int = 0
    end_col: int = 0
    signature: str = ""
    docstring: str | None = None
    ast_hash: str = ""
    signature_hash: str = ""
    parent_qualname: str | None = None
    return_type: str | None = None
    decorators: list[str] = Field(default_factory=list)


class Edge(BaseModel):
    """Directed edge between two symbol qualified names with source location."""

    model_config = ConfigDict(from_attributes=True)

    source_qualname: str
    target_qualname: str
    kind: EdgeKind
    file_path: str
    line: int
    col: int = 0
    resolved: bool = False


class ReferenceSite(BaseModel):
    """Unresolved reference coordinate queued for Pass 2 LSP resolution."""

    source_qualname: str
    name: str
    edge_hint: EdgeKind
    file_path: str
    line: int
    col: int


class OutlineItem(BaseModel):
    """Hierarchical outline entry representing a symbol within a module."""

    model_config = ConfigDict(from_attributes=True)

    qualname: str
    name: str
    kind: SymbolKind
    start_line: int
    end_line: int
    signature: str = ""
    docstring: str | None = None
    ast_hash: str = ""
    children: list[OutlineItem] = Field(default_factory=list)


class FileOutline(BaseModel):
    """Structured outline response returned for a Python source file."""

    file_path: str
    module_qualname: str
    line_count: int
    items: list[OutlineItem] = Field(default_factory=list)


class SymbolSlice(BaseModel):
    """Line-numbered source slice and local dependency context for a symbol."""

    qualname: str
    file_path: str
    kind: SymbolKind
    start_line: int
    end_line: int
    ast_hash: str = ""
    source: str
    context_imports: list[str] = Field(default_factory=list)
    referenced_fields: list[str] = Field(default_factory=list)
    collapsed_methods: list[str] = Field(default_factory=list)


class ExternalContract(BaseModel):
    """Public signature summary extracted from a stdlib or third-party symbol."""

    module: str
    symbol: str
    file_path: str
    kind: SymbolKind
    signature: str
    docstring: str | None = None
    members: list[str] = Field(default_factory=list)


class LspResult(BaseModel):
    """Normalized payload returned by LSP inspection actions."""

    action: Literal[
        "type_info",
        "references",
        "call_hierarchy",
        "diagnostics",
        "rename_preview",
    ]
    file_path: str
    line: int | None = None
    col: int | None = None
    data: dict[str, object] | list[dict[str, object]] = Field(default_factory=dict)
    error: str | None = None


OutlineItem.model_rebuild()
