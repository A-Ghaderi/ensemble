"""Which in-repo files a source file imports: the edges of the dependency graph.

Each language has a small resolver that maps import statements to repo-relative files that actually
exist. Anything that can't be resolved to a file in the repo (third-party packages, stdlib, generated
code) is dropped: the graph only needs to answer "whose work depends on the file I just changed?".
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator

from ..paths import normalize_path, suffix
from . import cfamily
from .symbols import MAX_ANALYZE_BYTES

MAX_IMPORTS = 200
MAX_GO_FILES_PER_PACKAGE = 20
MAX_SIBLINGS = 40
"""At most this many files of the same package are read to see which ones a file uses."""
MAX_SIBLING_BYTES = 200_000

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
_JVM_IMPORT = re.compile(r"^\s*import\s+(static\s+)?([\w.]+?)(\.\*)?\s*;", re.M)
_JVM_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)\s*;?", re.M)
_GO_MODULE = re.compile(r"^module\s+(\S+)", re.M)
_GO_TOP_NAME = re.compile(r"^(?:func|type|const|var)\s+([A-Za-z_]\w*)", re.M)
_GO_GROUP_NAME = re.compile(r"^\s+([A-Za-z_]\w*)\b")
_WORD = re.compile(r"[A-Za-z_]\w*")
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


def _loose_json(text: str) -> object:
    """tsconfig.json allows comments and trailing commas: drop both (never inside strings), then parse."""
    _, without_comments = cfamily.mask(text, "json")
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", without_comments))


def _ts_aliases(repo: _Repo, path: str) -> list[tuple[str, list[str]]]:
    """``(pattern, targets)`` from the nearest tsconfig.json or jsconfig.json, repo-relative."""
    here = os.path.dirname(path)
    while True:
        for name in ("tsconfig.json", "jsconfig.json"):
            config = normalize_path(f"{here}/{name}") if here else name
            if repo.file(config):
                try:
                    with open(os.path.join(repo.root, config), encoding="utf-8") as f:
                        data = _loose_json(f.read())
                except (OSError, ValueError):
                    return []
                options = data.get("compilerOptions") if isinstance(data, dict) else None
                if not isinstance(options, dict):
                    return []
                base = normalize_path(os.path.join(here, str(options.get("baseUrl") or ".")))
                aliases = [
                    (str(pattern), [normalize_path(os.path.join(base, str(t))) for t in targets])
                    for pattern, targets in (options.get("paths") or {}).items()
                    if isinstance(targets, list)
                ]
                if options.get("baseUrl"):
                    aliases.append(("*", [normalize_path(os.path.join(base, "*"))]))
                return aliases
        if not here:
            return []
        here = os.path.dirname(here)


def _ts_bases(spec: str, aliases: list[tuple[str, list[str]]]) -> list[str]:
    for pattern, targets in aliases:
        if pattern.endswith("*") and spec.startswith(pattern[:-1]):
            rest = spec[len(pattern) - 1 :]
            return [t.replace("*", rest) for t in targets]
        if pattern == spec:
            return list(targets)
    if spec.startswith(("@/", "~/")):  # common bundler alias for src/
        return [normalize_path("src/" + spec[2:])]
    return []


def _javascript(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    aliases: list[tuple[str, list[str]]] | None = None
    for m in _JS_IMPORT.finditer(source):
        spec = m.group(1)
        if spec.startswith("."):
            bases = [normalize_path(os.path.join(os.path.dirname(path), spec))]
        else:
            if aliases is None:
                aliases = _ts_aliases(repo, path)
            bases = _ts_bases(spec, aliases)  # a package when nothing maps it
        for base in bases:
            candidates = [base, *(base + e for e in JS_EXTS), *(f"{base}/index{e}" for e in JS_EXTS)]
            hit = next((c for c in candidates if repo.file(c)), None)
            if hit:
                yield hit
                break


# --------------------------------------------------------------------------- go


def _go_module(repo: _Repo, path: str) -> tuple[str, str] | None:
    """``(module path, its folder)`` from the nearest go.mod above *path*."""
    here = os.path.dirname(path)
    while True:
        mod = normalize_path(f"{here}/go.mod") if here else "go.mod"
        if repo.file(mod):
            try:
                with open(os.path.join(repo.root, mod), encoding="utf-8") as f:
                    found = _GO_MODULE.search(f.read(20_000))
            except OSError:
                return None
            return (found.group(1), here) if found else None
        if not here:
            return None
        here = os.path.dirname(here)


def _read_small(repo: _Repo, rel: str) -> str | None:
    try:
        full = os.path.join(repo.root, rel)
        if os.path.getsize(full) > MAX_SIBLING_BYTES:
            return None
        with open(full, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _used_words(source: str, lang: str) -> set[str]:
    """Identifiers in *source* outside comments and literals."""
    structure, _ = cfamily.mask(source, lang)
    return set(_WORD.findall(structure))


def _go_names(source: str) -> set[str]:
    """Top-level names a Go file defines (functions, types, constants, variables; not methods)."""
    names = set(_GO_TOP_NAME.findall(source))
    for group in re.finditer(r"^(?:const|var|type)\s*\(([^)]*)\)", source, re.M):
        for line in group.group(1).splitlines():
            if m := _GO_GROUP_NAME.match(line):
                names.add(m.group(1))
    return names


def _go(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    specs = _GO_IMPORT_ONE.findall(source)
    for block in _GO_IMPORT_BLOCK.findall(source):
        specs += _GO_QUOTED.findall(block)
    module = _go_module(repo, path)
    for spec in specs:
        if module is not None:
            name, folder = module
            if spec != name and not spec.startswith(name + "/"):
                continue  # the standard library or another module
            package_dir = normalize_path(os.path.join(folder, spec[len(name) + 1 :])) if spec != name else folder
            candidates = [package_dir] if repo.dir(package_dir) else []
        else:  # no go.mod: the repo directory the import path ends with
            tail = spec.split("/")
            candidates = [d for d in ("/".join(tail[k:]) for k in range(len(tail))) if repo.dir(d)][:1]
        for package_dir in candidates:
            files = [f for f in repo.listdir(package_dir) if f.endswith(".go") and not f.endswith("_test.go")]
            yield from (normalize_path(f"{package_dir}/{f}") for f in files[:MAX_GO_FILES_PER_PACKAGE])
    # the same package needs no import: a sibling counts when this file uses a name it defines
    here = os.path.dirname(path)
    used = _used_words(source, "go")
    siblings = [f for f in repo.listdir(here or ".") if f.endswith(".go") and not f.endswith("_test.go")]
    for name in siblings[:MAX_SIBLINGS]:
        rel = normalize_path(f"{here}/{name}") if here else name
        if rel == path:
            continue
        text = _read_small(repo, rel)
        if text is not None and _go_names(text) & used:
            yield rel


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


def _jvm_roots(path: str, source: str) -> list[str]:
    """Source roots to resolve imports in: this file's own (from its package line) first."""
    roots = []
    package = _JVM_PACKAGE.search(source)
    folder = os.path.dirname(path)
    if package:
        tail = package.group(1).replace(".", "/")
        if folder == tail or folder.endswith("/" + tail):
            roots.append(folder[: len(folder) - len(tail)].rstrip("/"))
    roots += ["", "src/main/java", "src/main/kotlin", "src/test/java", "src"]
    return list(dict.fromkeys(roots))


def _jvm_class_file(repo: _Repo, roots: list[str], dotted: str) -> str | None:
    """The file defining *dotted* (``a.b.C``, ``a.b.C.Inner``, ``a.b.C.member``): its longest file prefix."""
    parts = dotted.split(".")
    for k in range(len(parts), 0, -1):
        rel = "/".join(parts[:k])
        for root in roots:
            for ext in JVM_EXTS:
                cand = normalize_path(f"{root}/{rel}{ext}" if root else rel + ext)
                if repo.file(cand):
                    return cand
    return None


def _jvm_package_files(repo: _Repo, roots: list[str], package: str) -> list[str]:
    for root in roots:
        folder = normalize_path(f"{root}/{package.replace('.', '/')}" if root else package.replace(".", "/"))
        if repo.dir(folder):
            return [normalize_path(f"{folder}/{f}") for f in repo.listdir(folder) if f.endswith(JVM_EXTS)]
    return []


def _jvm(root: str, path: str, source: str) -> Iterator[str]:
    repo = _Repo(root)
    roots = _jvm_roots(path, source)
    used = _used_words(source, "java" if path.endswith(".java") else "ts")

    def stem(rel: str) -> str:
        return os.path.splitext(os.path.basename(rel))[0]

    for static, dotted, wildcard in _JVM_IMPORT.findall(source):
        if wildcard and not static:  # a whole package: the classes this file names
            yield from (f for f in _jvm_package_files(repo, roots, dotted) if stem(f) in used)
            continue
        found = _jvm_class_file(repo, roots, dotted)
        if found:
            yield found
    # the same package needs no import: a sibling counts when this file names its class
    here = os.path.dirname(path)
    siblings = [f for f in repo.listdir(here or ".") if f.endswith(JVM_EXTS)]
    for name in siblings[:MAX_SIBLINGS]:
        rel = normalize_path(f"{here}/{name}") if here else name
        if rel != path and stem(rel) in used:
            yield rel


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
