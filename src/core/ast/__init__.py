"""Pure static AST extraction, hashing, outlining, slicing, and external contracts."""

from __future__ import annotations

from core.ast.extractor import (
    ExtractionResult,
    extract_file,
    module_qualname_for_path,
    symbol_at_line,
)
from core.ast.hashing import compute_ast_hash, compute_signature_hash, format_signature
from core.ast.slicer import (
    get_file_outline,
    read_external_contract,
    resolve_module_source,
    slice_symbol,
)

__all__ = [
    "ExtractionResult",
    "compute_ast_hash",
    "compute_signature_hash",
    "extract_file",
    "format_signature",
    "get_file_outline",
    "module_qualname_for_path",
    "read_external_contract",
    "resolve_module_source",
    "slice_symbol",
    "symbol_at_line",
]
