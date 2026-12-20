"""Lightweight, dependency-free code intelligence that runs on developer machines.

Answers two questions about a change without shipping any code to the server:
which definitions it touches (:mod:`.symbols`) and which files it depends on (:mod:`.imports`).
"""

from .imports import extract_imports
from .symbols import (
    Definition,
    changed_ranges,
    definitions,
    interface_changes,
    line_delta,
    locate,
    signatures,
    symbols_at,
    symbols_of_rewrite,
    symbols_of_snippets,
)

__all__ = [
    "Definition",
    "changed_ranges",
    "definitions",
    "extract_imports",
    "interface_changes",
    "line_delta",
    "locate",
    "signatures",
    "symbols_at",
    "symbols_of_rewrite",
    "symbols_of_snippets",
]
