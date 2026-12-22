"""Which definitions (functions, classes, methods) a change touches.

Python is parsed with :mod:`ast` for exact results. Other languages use definition regexes plus brace
(C-family, Go, Rust, JS/TS, Java/Kotlin/Swift) or indentation (Ruby) matching: not a compiler, but
precise enough to tell "same function" from "same file", which is what collision detection needs.

Symbols are qualified with their container: ``Invoice.total``, ``Server.Handle`` (Go receivers).
"""

from __future__ import annotations

import ast
import difflib
import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..paths import is_test_file, suffix
from . import cfamily

MAX_SYMBOLS = 20

MAX_ANALYZE_BYTES = 2_000_000


@dataclass
class Definition:
    name: str  # qualified, e.g. "Invoice.total"
    start: int  # 1-based inclusive
    end: int  # 1-based inclusive
    header: str | None = None
    """Set by the structural readers (:mod:`.cfamily`); otherwise read from the lines when needed."""
    public: bool | None = None
    """Whether another file can reach it, when the reader knows; otherwise decided by the name."""


# --------------------------------------------------------------------------- definitions


def _python_defs(source: str) -> list[Definition] | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    out: list[Definition] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                out.append(Definition(name, start, child.end_lineno or child.lineno))
                visit(child, name + ".")
            elif isinstance(child, (ast.Assign, ast.AnnAssign)) and not prefix:
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                for t in targets:
                    if isinstance(t, ast.Name) and t.id.isupper():
                        out.append(Definition(t.id, child.lineno, child.end_lineno or child.lineno))

    visit(tree, "")
    return out


_BRACE_DEF_PATTERNS = [
    # JS / TS
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"),
    re.compile(
        r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=>"
    ),
    re.compile(r"^\s*(?:export\s+)?(?:interface|enum|type)\s+([A-Za-z_$][\w$]*)"),
    # Go: methods are qualified by receiver type (Recv.Method), plain funcs by name
    re.compile(r"^\s*func\s+\(\s*(?:\w+\s+)?\*?\s*([A-Za-z_]\w*)(?:\[[^\]]*\])?\s*\)\s*([A-Za-z_]\w*)"),
    re.compile(r"^\s*func\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)"),
    # Rust
    re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|mod)\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*impl(?:<[^>]*>)?\s+(?:[\w:<>]+\s+for\s+)?([A-Za-z_]\w*)"),
    # Java / Kotlin / C# / Swift / C-family
    re.compile(
        r"^\s*(?:(?:public|private|protected|internal|static|final|abstract|sealed|data|open|override|partial)\s+)*"
        r"(?:class|interface|enum|record|struct|object)\s+([A-Za-z_]\w*)"
    ),
    re.compile(
        r"^\s*(?:(?:public|private|protected|internal|static|final|abstract|synchronized|override|async|virtual)\s+)+"
        r"[\w<>\[\],.? ]+\s+([A-Za-z_]\w*)\s*\([^;]*$"
    ),
    re.compile(r"^\s*(?:fun|func)\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?([A-Za-z_]\w*)\s*\("),
    # JS/TS class methods: `  async foo(a, b) {`
    re.compile(
        r"^\s+(?:(?:public|private|protected|static|async|get|set|readonly)\s+)*([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*(?::\s*[^{]+)?\{\s*$"
    ),
]
_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "with", "new"}
_RUBY_DEF = re.compile(r"^(\s*)(?:def\s+(?:self\.)?([A-Za-z_]\w*[?!=]?)|class\s+([A-Z]\w*)|module\s+([A-Z]\w*))")


def _strip_strings(line: str) -> str:
    line = re.sub(r'"(?:\\.|[^"\\])*"', '""', line)
    line = re.sub(r"'(?:\\.|[^'\\])*'", "''", line)
    line = re.sub(r"`(?:\\.|[^`\\])*`", "``", line)
    return re.sub(r"//.*$", "", line)


def _brace_defs(source: str) -> list[Definition]:
    lines = source.splitlines()
    defs: list[tuple[str, int, int]] = []  # name, start, end
    for idx, line in enumerate(lines):
        for pat in _BRACE_DEF_PATTERNS:
            m = pat.match(line)
            if m and m.group(1) not in _KEYWORDS:
                end = _brace_block_end(lines, idx)
                name = f"{m.group(1)}.{m.group(2)}" if (m.lastindex or 0) >= 2 else m.group(1)
                defs.append((name, idx + 1, end))
                break
    # qualify nested definitions with their container (Class.method)
    out: list[Definition] = []
    for name, start, end in defs:
        parents = [d for d in defs if d[1] < start and d[2] >= end and d[0] != name]
        qualified = f"{max(parents, key=lambda d: d[1])[0]}.{name}" if parents else name
        out.append(Definition(qualified, start, end))
    return out


def _brace_block_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    opened = False
    for idx in range(start_idx, min(len(lines), start_idx + 5000)):
        text = _strip_strings(lines[idx])
        for ch in text:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
                if opened and depth <= 0:
                    return idx + 1
        if not opened and idx > start_idx + 3:
            # declaration without a body (e.g. abstract method / type alias)
            return start_idx + 1
        if not opened and text.rstrip().endswith(";"):
            return idx + 1
    return start_idx + 1 if not opened else len(lines)


def _indent_defs(source: str) -> list[Definition]:
    """Ruby-ish (``def``/``end``) fallback, also used for unparsable Python."""
    lines = source.splitlines()
    defs = []
    py_def = re.compile(r"^(\s*)(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)")
    for idx, line in enumerate(lines):
        m = py_def.match(line)
        name = m.group(2) if m else None
        indent = len(m.group(1)) if m else 0
        if not m:
            r = _RUBY_DEF.match(line)
            if r:
                name = r.group(2) or r.group(3) or r.group(4)
                indent = len(r.group(1))
        if not name:
            continue
        end = len(lines)
        for j in range(idx + 1, len(lines)):
            s = lines[j]
            if s.strip() and (len(s) - len(s.lstrip())) <= indent and not s.lstrip().startswith(("#", ")", "]", "}")):
                end = j if s.strip() != "end" else j + 1
                break
        defs.append((name, idx + 1, end, indent))
    out = []
    for name, start, end, indent in defs:
        parents = [d for d in defs if d[1] < start and d[2] >= end and d[3] < indent]
        qualified = f"{max(parents, key=lambda d: d[1])[0]}.{name}" if parents else name
        out.append(Definition(qualified, start, end))
    return out


def definitions(source: str, path: str) -> list[Definition]:
    if len(source) > MAX_ANALYZE_BYTES:
        return []
    ext = suffix(path)
    if ext in (".py", ".pyi"):
        defs = _python_defs(source)
        return defs if defs is not None else _indent_defs(source)
    if ext in (".rb", ".rake"):
        return _indent_defs(source)
    lang = cfamily.language(ext)
    if lang is not None:
        return [Definition(f.name, f.start, f.end, f.header, f.public) for f in cfamily.read(source, lang)]
    return _brace_defs(source)


def symbols_at(source: str, path: str, ranges: Iterable[tuple[int, int]]) -> list[str]:
    """Innermost definitions overlapping any of the 1-based inclusive line *ranges*."""
    defs = definitions(source, path)
    found: list[str] = []
    for lo, hi in ranges:
        hits = [d for d in defs if d.start <= hi and d.end >= lo]
        # keep only the innermost hits (drop containers of other hits)
        inner = [
            d
            for d in hits
            if not any(
                o is not d and o.start >= d.start and o.end <= d.end and o.name.startswith(d.name + ".") for o in hits
            )
        ]
        for d in inner:
            if d.name not in found:
                found.append(d.name)
    return found[:MAX_SYMBOLS]


def locate(content: str, snippet: str) -> tuple[int, int] | None:
    """1-based inclusive line range of the first occurrence of *snippet* in *content*."""
    if not snippet:
        return None
    pos = content.find(snippet)
    if pos < 0:
        return None
    start = content.count("\n", 0, pos) + 1
    return start, start + snippet.count("\n")


def changed_ranges(old: str, new: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Changed line ranges of a rewrite, in (old, new) coordinates."""
    matcher = difflib.SequenceMatcher(a=old.splitlines(), b=new.splitlines(), autojunk=False)
    old_ranges: list[tuple[int, int]] = []
    new_ranges: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            old_ranges.append((i1 + 1, max(i1 + 1, i2)))
            new_ranges.append((j1 + 1, max(j1 + 1, j2)))
    return old_ranges, new_ranges


def line_delta(old: str, new: str) -> tuple[int, int]:
    """``(added, removed)`` line counts between two texts."""
    added = removed = 0
    for line in difflib.ndiff(old.splitlines(), new.splitlines()):
        if line.startswith("+ "):
            added += 1
        elif line.startswith("- "):
            removed += 1
    return added, removed


def symbols_of_snippets(path: str, content: str, snippets: Iterable[str]) -> list[str]:
    """Symbols enclosing where each snippet occurs in *content* (snippets not found are ignored)."""
    ranges = [r for r in (locate(content, s) for s in snippets) if r]
    return symbols_at(content, path, ranges) if ranges else []


def symbols_of_rewrite(path: str, old: str, new: str) -> list[str]:
    """Symbols touched by replacing *old* with *new* wholesale (in either version)."""
    if not old:
        return []  # a brand-new file can't collide at symbol level
    old_ranges, new_ranges = changed_ranges(old, new)
    found = symbols_at(old, path, old_ranges)
    found += [s for s in symbols_at(new, path, new_ranges) if s not in found]
    return found[:MAX_SYMBOLS]


MAX_SIGNATURES = 15
MAX_SIGNATURE_CHARS = 160
_HEADER_END = re.compile(r"(?::|\{|=>|;)\s*$")
_PY_HEADER = re.compile(r"^(?:async\s+)?(?:def|class)\s")


def signatures(source: str, path: str, names: Iterable[str] | None = None) -> list[str]:
    """Header lines of definitions (``def format_size(n: int) -> str``): what they are, never their bodies.

    With *names*, only those definitions; without, every definition in *source*.
    """
    wanted = set(names) if names is not None else None
    if wanted is not None and not wanted:
        return []
    lines = source.splitlines()
    python = suffix(path) in (".py", ".pyi")
    out: list[str] = []
    for d in definitions(source, path):
        if wanted is not None and d.name not in wanted:
            continue
        header = _header(lines, d) if d.public is None else d.header
        if not header or (python and not _PY_HEADER.match(header)):  # a constant's value is not a signature
            continue
        if header not in out:
            out.append(header)
        if len(out) >= MAX_SIGNATURES:
            break
    return out


def _header(lines: list[str], d: Definition) -> str:
    parts: list[str] = []
    for index in range(d.start - 1, min(d.end, d.start + 5, len(lines))):
        text = lines[index].strip()
        if not text or (text.startswith("@") and not parts):
            continue  # decorators
        parts.append(text)
        if _HEADER_END.search(text):
            break
    header = re.sub(r"\s+", " ", " ".join(parts))
    header = re.sub(r"\s*(?::|\{)\s*$", "", header)
    header = re.sub(r"\(\s+", "(", header)
    header = re.sub(r",?\s+\)", ")", header)
    return header if len(header) <= MAX_SIGNATURE_CHARS else header[: MAX_SIGNATURE_CHARS - 1] + "…"


MAX_INTERFACE_CHANGES = 10


def _public_headers(source: str, path: str) -> dict[str, str]:
    """Header line of each definition others could call (names without a leading underscore)."""
    lines = source.splitlines()
    python = suffix(path) in (".py", ".pyi")
    found: dict[str, str] = {}
    for d in definitions(source, path):
        if d.public is not None:  # the reader knew (export, private, nesting)
            if d.public and d.header:
                found.setdefault(d.name, d.header)
            continue
        if any(part.startswith("_") and not _dunder(part) for part in d.name.split(".")):
            continue
        header = _header(lines, d)
        if header and _header_complete(lines, d) and not (python and not _PY_HEADER.match(header)):
            found.setdefault(d.name, header)
    return found


def _dunder(name: str) -> bool:
    """``__init__`` and friends: called from outside, despite the underscores."""
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def public_definitions(source: str, path: str) -> list[str]:
    """Names of the definitions in *source* that other files could call (see :func:`_public_headers`)."""
    return list(_public_headers(source, path))


def _header_complete(lines: list[str], d: Definition) -> bool:
    """Whether the definition's header ends inside *lines* (a snippet can stop in the middle of one)."""
    return any(_HEADER_END.search(lines[i].strip()) for i in range(d.start - 1, min(d.end, d.start + 5, len(lines))))


def interface_changes(
    path: str, before: Iterable[str], after: str, added_in: Iterable[str] | None = None
) -> list[dict[str, str | None]]:
    """Public definitions in *before* (the old file, or the snippets an edit replaced) whose header line
    differs in *after* (``kind`` ``changed``), or that are gone from it (``removed``, ``after`` ``None``).
    When something was removed, public definitions that are new in *added_in* (the text the edit wrote;
    default: all of *after*) come too (``added``, ``before`` empty): what likely replaces it. Header lines
    only, never bodies: ``{"symbol", "kind", "before", "after"}``. Tests have no interface: nothing
    calls a test function, so renaming one is nobody else's concern."""
    if is_test_file(path):
        return []
    now = _public_headers(after, path)
    by_last: dict[str, list[str]] = {}
    for name, header in now.items():
        by_last.setdefault(name.rsplit(".", 1)[-1], []).append(header)
    out: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for chunk in before:
        for name, header in _public_headers(chunk, path).items():
            if name in seen:
                continue
            seen.add(name)
            if name in now:
                current: str | None = now[name]
            else:  # a snippet cut out of a class names a method without its class
                same = by_last.get(name.rsplit(".", 1)[-1], [])
                current = header if header in same else (same[0] if len(same) == 1 else None)
            if current != header:
                kind = "removed" if current is None else "changed"
                out.append({"symbol": name, "kind": kind, "before": header, "after": current})
    if any(c["kind"] == "removed" for c in out):
        known = {n.rsplit(".", 1)[-1] for n in seen}
        sources = [after] if added_in is None else list(added_in)
        for chunk in sources:
            for name, header in _public_headers(chunk, path).items():
                last = name.rsplit(".", 1)[-1]
                if last not in known and header in by_last.get(last, []):
                    known.add(last)
                    out.append({"symbol": name, "kind": "added", "before": "", "after": header})
    changed = [c for c in out if c["kind"] != "added"]
    return (changed[:MAX_INTERFACE_CHANGES] + [c for c in out if c["kind"] == "added"][:3]) if changed else []
