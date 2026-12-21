"""Which in-repo files a source file imports: the edges of the dependency graph.

Each language has a small resolver that maps import statements to repo-relative files that actually
exist. Anything that can't be resolved to a file in the repo (third-party packages, stdlib, generated
code) is dropped: the graph only needs to answer "whose work depends on the file I just changed?".
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator

from ..paths import normalize_path, suffix
from .symbols import MAX_ANALYZE_BYTES

MAX_IMPORTS = 200
MAX_GO_FILES_PER_PACKAGE = 20

JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte")
JVM_EXTS = (".java", ".kt", ".scala")

_PY_IMPORT = re.compile(r"^\s*(?:from\s+(\.*[\w.]*)\s+import\s+(\([^)]*\)|[\w*, ]+)|import\s+([\w., ]+))", re.M)
_JS_IMPORT = re.compile(
    r"""(?:import\s[^'"]*?from\s*|import\s*\(?\s*|require\s*\(\s*|export\s[^'"]*?from\s*)['"]([^'"]+)['"]"""
)
_GO_IMPORT_BLOCK = re.compile(r"import\s*\(([^)]*)\)", re.S)
_GO_IMPORT_ONE = re.compile(r'import\s+(?:\w+\s+)?"([^"]+)"')
_GO_QUOTED = re.compile(r'"([^"]+)"')
_RUST_MOD = re.compile(r"^\s*(?:pub\s+)?mod\s+(\w+)\s*;", re.M)
_RUST_USE = re.compile(r"^\s*(?:pub\s+)?use\s+crate::([\w:]+)", re.M)
_JVM_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+)\s*;", re.M)
_COMMENT = re.compile(r"#[^\n]*")
_RUBY_REQUIRE = re.compile(r"""^\s*(require_relative|require)\s*\(?\s*['"]([^'"]+)['"]""", re.M)

Resolver = Callable[[str, str, str], Iterator[str]]
"""``(root, path, source) -> repo-relative imported files`` (may yield duplicates)."""


class _Repo:
    """Existence checks against the working tree, relative to *root*."""

    def __init__(self, root: str) -> None:
        self.root = root

    def file(self, rel: str) -> bool:
        return bool(rel) and os.path.isfile(os.path.join(self.root, rel))

    def dir(self, rel: str) -> bool:
        return bool(rel) and os.path.isdir(os.path.join(self.root, rel))

    def listdir(self, rel: str) -> list[str]:
        return sorted(os.listdir(os.path.join(self.root, rel)))


# --------------------------------------------------------------------------- python


def _python_module_files(repo: _Repo, path: str, module: str, names: list[str]) -> list[str]:
    if module.startswith("."):
        dots = len(module) - len(module.lstrip("."))
        here = os.path.dirname(path)
        parts = here.split("/") if here else []
        if dots > 1:
            parts = parts[: len(parts) - (dots - 1)]
        rest = module.lstrip(".")
        bases = ["/".join(parts + (rest.split(".") if rest else []))]
    else:
        rel = module.replace(".", "/")
        bases = [rel, f"src/{rel}", f"lib/{rel}", f"app/{rel}"]
    for raw in bases:
        base = normalize_path(raw)
        found = [c for c in (f"{base}.py", f"{base}/__init__.py") if repo.file(c)]
        found += [c for c in (normalize_path(f"{base}/{n}.py") for n in names) if repo.file(c)]  # `from pkg import mod`
        if found:
            return found
    return []


def _python(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    for m in _PY_IMPORT.finditer(source):
        module, imported, plain = m.group(1), m.group(2), m.group(3)
        if module is not None:
            names = [n.strip(" ()\n\t").split(" as ")[0].strip() for n in _COMMENT.sub("", imported).split(",")]
            yield from _python_module_files(repo, path, module, [n for n in names if n and n != "*"])
        else:
            for entry in plain.split(","):
                mod = entry.strip().split(" as ")[0]
                if mod:
                    yield from _python_module_files(repo, path, mod, [])


# --------------------------------------------------------------------------- javascript / typescript


def _javascript(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    for m in _JS_IMPORT.finditer(source):
        spec = m.group(1)
        if spec.startswith("."):
            base = normalize_path(os.path.join(os.path.dirname(path), spec))
        elif spec.startswith(("@/", "~/")):  # common bundler alias for src/
            base = normalize_path("src/" + spec[2:])
        else:
            continue  # a package
        candidates = [base, *(base + e for e in JS_EXTS), *(f"{base}/index{e}" for e in JS_EXTS)]
        hit = next((c for c in candidates if repo.file(c)), None)
        if hit:
            yield hit


# --------------------------------------------------------------------------- go


def _go(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    specs = _GO_IMPORT_ONE.findall(source)
    for block in _GO_IMPORT_BLOCK.findall(source):
        specs += _GO_QUOTED.findall(block)
    for spec in specs:
        # module-qualified import ("github.com/acme/shop/billing") → the repo directory it ends with
        tail = spec.split("/")
        for k in range(len(tail)):
            package_dir = "/".join(tail[k:])
            if repo.dir(package_dir):
                files = [f for f in repo.listdir(package_dir) if f.endswith(".go") and not f.endswith("_test.go")]
                yield from (normalize_path(f"{package_dir}/{f}") for f in files[:MAX_GO_FILES_PER_PACKAGE])
                break


# --------------------------------------------------------------------------- rust


def _rust(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    here = os.path.dirname(path)
    for mod in _RUST_MOD.findall(source):
        for cand in (normalize_path(f"{here}/{mod}.rs"), normalize_path(f"{here}/{mod}/mod.rs")):
            if repo.file(cand):
                yield cand
    for use in _RUST_USE.findall(source):
        parts = use.split("::")
        for k in range(len(parts), 0, -1):  # longest module path that exists
            cand = normalize_path("src/" + "/".join(parts[:k]) + ".rs")
            if repo.file(cand):
                yield cand
                break


# --------------------------------------------------------------------------- jvm


def _jvm(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    for imp in _JVM_IMPORT.findall(source):
        rel = imp.replace(".", "/")
        for prefix in ("", "src/main/java/", "src/main/kotlin/", "src/"):
            for ext in JVM_EXTS:
                cand = normalize_path(prefix + rel + ext)
                if repo.file(cand):
                    yield cand


# --------------------------------------------------------------------------- ruby


def _ruby(root: str, path: str, source: str) -> Iterator[str]:
    """``require_relative`` from the file's folder; ``require`` from ``lib/`` (the usual load path) or the root."""
    repo = _Repo(root)
    here = os.path.dirname(path)
    for kind, target in _RUBY_REQUIRE.findall(source):
        name = target if target.endswith(".rb") else target + ".rb"
        bases = [here] if kind == "require_relative" else ["lib", ""]
        for base in bases:
            cand = normalize_path(os.path.normpath(os.path.join(base, name)))
            if not cand.startswith("../") and repo.file(cand):
                yield cand
                break


_RESOLVERS: dict[str, Resolver] = {
    ".py": _python,
    ".pyi": _python,
    ".go": _go,
    ".rs": _rust,
    ".rb": _ruby,
    **dict.fromkeys(JS_EXTS, _javascript),
    **dict.fromkeys(JVM_EXTS, _jvm),
}


def supported(path: str) -> bool:
    """Whether imports of *path*'s language are understood."""
    return suffix(path) in _RESOLVERS


def extract_imports(root: str, path: str, source: str) -> list[str]:
    """Repo-relative, de-duplicated files imported by *path* (never *path* itself)."""
    resolver = _RESOLVERS.get(suffix(path))
    if resolver is None or len(source) > MAX_ANALYZE_BYTES:
        return []
    found: list[str] = []
    try:
        for f in resolver(root, path, source):
            if f != path and f not in found:
                found.append(f)
                if len(found) >= MAX_IMPORTS:
                    break
    except (OSError, ValueError):
        return []
    return found
