"""Definitions in TypeScript/JavaScript, Go and Java, read structurally rather than line by line.

Not a compiler, but close enough to answer "which function does this edit touch, what is its header,
and could another file call it?" the way :mod:`ast` does for Python:

1. :func:`mask` blanks comments and the insides of string, template, character and regex literals
   (Java text blocks and Go raw strings too), keeping every newline, so a ``{`` in a string or comment
   never counts and line numbers stay put.
2. Lines are read in order with a stack of enclosing blocks, so each line is known to be at the top
   level, in a class (interface, enum, record, struct) body, or in a function body. Each context has
   its own patterns: a method can only start in a class body, a nested function only in a function
   body, and a call statement is never mistaken for a definition.
3. :func:`_extent` finds where a declaration's header ends (its body's ``{``, an ``=>``, or the end
   of a bodiless declaration) and where it ends, by bracket depth on the masked text.

A *snippet* (an edit's old or new text) has no enclosing class, so indented lines at the top level are
also tried as class members: that is how a method cut out of its class is still recognised.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

MAX_SCAN: Final = 400_000
"""Characters a single declaration may span before the scan gives up on it."""
_IDENT_CHAR: Final = re.compile(r"[\w$]")
_REGEX_AFTER_WORDS: Final = frozenset(
    ("return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "instanceof", "yield", "await")
)
_CONTINUES_LINE: Final = re.compile(r"(?:[,(=|&:?+\-*/<]|=>|\bextends|\bimplements|\bthrows|\bnew|\breturn)\s*$")
_CONTINUES_FROM: Final = re.compile(r"^\s*(?:[{.?:|&]|=>|throws\b|extends\b|implements\b|permits\b)")


# --------------------------------------------------------------------------- masking


def mask(source: str, lang: str) -> tuple[str, str]:
    """``(structure, text)``: *structure* has comments and literal contents blanked; *text* only comments.

    Both keep the source's length and every newline. Literal delimiters stay, so ``x = ""`` still
    reads as an assignment of a string.
    """
    structure = list(source)
    text = list(source)
    n = len(source)

    def blank(chars: list[str], a: int, b: int) -> None:
        for k in range(max(a, 0), min(b, n)):
            if chars[k] != "\n":
                chars[k] = " "

    def string_end(i: int, quote: str) -> int:
        """Index just past the literal starting at *i* (unterminated: the end of its line)."""
        j = i + 1
        while j < n:
            c = source[j]
            if c == "\\":
                j += 2
                continue
            if c == quote:
                return j + 1
            if c == "\n":
                return j
            j += 1
        return n

    def template_end(i: int) -> int:
        j = i + 1
        while j < n:
            c = source[j]
            if c == "\\":
                j += 2
                continue
            if c == "`":
                return j + 1
            if c == "$" and j + 1 < n and source[j + 1] == "{":
                j = expression_end(j + 2)
                continue
            j += 1
        return n

    def expression_end(j: int) -> int:
        """Just past the ``}`` closing a template's ``${`` expression."""
        depth = 1
        while j < n and depth:
            c = source[j]
            if c in "\"'":
                j = string_end(j, c)
                continue
            if c == "`":
                j = template_end(j)
                continue
            depth += {"{": 1, "}": -1}.get(c, 0)
            j += 1
        return j

    def regex_allowed(i: int) -> bool:
        k = i - 1
        while k >= 0 and structure[k] in " \t\r\n":
            k -= 1
        if k < 0:
            return True
        c = structure[k]
        if _IDENT_CHAR.match(c):
            start = k
            while start > 0 and _IDENT_CHAR.match(structure[start - 1]):
                start -= 1
            return "".join(structure[start : k + 1]) in _REGEX_AFTER_WORDS
        return c not in ")]}\"'`"

    def regex_end(i: int) -> int:
        j, in_class = i + 1, False
        while j < n:
            c = source[j]
            if c == "\\":
                j += 2
                continue
            if c == "\n":
                return i + 1  # not a regex after all: a lone division sign
            if c == "[":
                in_class = True
            elif c == "]":
                in_class = False
            elif c == "/" and not in_class:
                j += 1
                while j < n and source[j].isalpha():
                    j += 1
                return j
            j += 1
        return i + 1

    i = 0
    while i < n:
        c = source[i]
        two = source[i : i + 2]
        if two == "//":
            j = source.find("\n", i)
            j = n if j < 0 else j
            blank(structure, i, j)
            blank(text, i, j)
            i = j
        elif two == "/*":
            j = source.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(structure, i, j)
            blank(text, i, j)
            i = j
        elif lang == "java" and source.startswith('"""', i):
            j = source.find('"""', i + 3)
            j = n if j < 0 else j + 3
            blank(structure, i + 1, j - 1)
            i = j
        elif c in "\"'":
            j = string_end(i, c)
            blank(structure, i + 1, j - 1)
            i = j
        elif c == "`" and lang == "go":
            j = source.find("`", i + 1)
            j = n if j < 0 else j + 1
            blank(structure, i + 1, j - 1)
            i = j
        elif c == "`":
            j = template_end(i)
            blank(structure, i + 1, j - 1)
            i = j
        elif c == "/" and lang == "ts" and regex_allowed(i):
            j = regex_end(i)
            blank(structure, i + 1, j - 1)
            i = j
        else:
            i += 1
    return "".join(structure), "".join(text)


# --------------------------------------------------------------------------- extents


@dataclass
class _Extent:
    header_end: int  # offset just past the header
    end: int  # offset of the declaration's last character
    body: bool  # has a ``{ … }`` body
    complete: bool  # its header ended inside the source


def _matching_brace(m: str, i: int) -> int:
    depth, n = 0, min(len(m), i + MAX_SCAN)
    for j in range(i, n):
        if m[j] == "{":
            depth += 1
        elif m[j] == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(m) - 1


def _next_line(m: str, i: int) -> str:
    """The first non-blank line after offset *i* (a newline)."""
    for line in m[i + 1 : i + 2000].split("\n"):
        if line.strip():
            return line
    return ""


def _expression_end(m: str, i: int) -> int:
    """End of an arrow function's expression body starting at *i*."""
    depth, n = 0, min(len(m), i + MAX_SCAN)
    j = i
    while j < n:
        c = m[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return j - 1
            depth -= 1
        elif depth == 0 and c in ";,":
            return j
        elif depth == 0 and c == "\n":
            line = m[m.rfind("\n", 0, j) + 1 : j]
            if line.strip() and not _CONTINUES_LINE.search(line) and not _CONTINUES_FROM.match(_next_line(m, j)):
                return j - 1
        j += 1
    return n - 1


def _extent(m: str, start: int) -> _Extent:
    depth, angles, n = 0, 0, min(len(m), start + MAX_SCAN)
    i = start
    while i < n:
        c = m[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth = max(0, depth - 1)
        elif c == "<" and depth == 0:
            angles += 1  # a generic parameter list: `class Repo<T extends { id: string }> {`
        elif c == ">" and depth == 0 and angles and m[i - 1] not in "=-":
            angles -= 1
        elif angles:
            pass
        elif depth == 0 and c == "{":
            return _Extent(i, _matching_brace(m, i), True, True)
        elif depth == 0 and c == ";":
            return _Extent(i, i, False, True)
        elif depth == 0 and c == "=" and m.startswith("=>", i):
            after = i + 2
            k = after
            while k < n and m[k] in " \t\r\n":
                k += 1
            if k < n and m[k] == "{":
                return _Extent(after, _matching_brace(m, k), True, True)
            return _Extent(after, _expression_end(m, after), False, True)
        elif depth == 0 and c == "\n":
            line = m[m.rfind("\n", 0, i) + 1 : i]
            if not _CONTINUES_LINE.search(line) and not _CONTINUES_FROM.match(_next_line(m, i)):
                return _Extent(i, i - 1, False, True)
        i += 1
    return _Extent(n, n - 1, False, False)


# --------------------------------------------------------------------------- definitions


@dataclass
class Found:
    """One definition: qualified name, 1-based inclusive lines, header, and whether other files reach it."""

    name: str
    start: int
    end: int
    header: str | None
    public: bool


@dataclass
class _Block:
    kind: str  # "class" (members), "function" (statements), "module" (top-level declarations)
    end: int  # last line
    name: str | None  # qualified name, None when anonymous
    public: bool
    children: list[str] = field(default_factory=list)


_HEADER_DECORATORS: Final = re.compile(r"^(?:@[\w.]+(?:\([^()]*\))?\s+)+")


def _header_text(text: str, start: int, end: int) -> str:
    header = re.sub(r"\s+", " ", text[start:end]).strip()
    header = _HEADER_DECORATORS.sub("", header)
    header = re.sub(r"\(\s+", "(", header)
    header = re.sub(r",?\s+\)", ")", header)
    header = re.sub(r"\s*[{;]$", "", header).strip()
    return header if len(header) <= 160 else header[:159] + "…"


class _Reader:
    """Walks the masked lines with a stack of enclosing blocks; subclasses say what starts a definition."""

    lang = ""
    member_kinds: frozenset[str] = frozenset({"class"})

    def __init__(self, source: str) -> None:
        self.source = source
        self.m, self.text = mask(source, self.lang)
        self.lines = self.m.split("\n")
        self.offsets = [0]
        for line in self.lines[:-1]:
            self.offsets.append(self.offsets[-1] + len(line) + 1)
        self.stack: list[_Block] = []
        self.found: list[Found] = []

    def line_of(self, offset: int) -> int:
        lo, hi = 0, len(self.offsets) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.offsets[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def parent(self) -> _Block | None:
        return next((b for b in reversed(self.stack) if b.name is not None), None)

    def add(self, name: str, idx: int, kind: str, public: bool, at: int | None = None) -> _Block | None:
        """Record a definition starting on line *idx* (0-based); returns the block it opens, if any."""
        start = self.offsets[idx] + (at if at is not None else len(self.lines[idx]) - len(self.lines[idx].lstrip()))
        ext = _extent(self.m, start)
        end_line = max(idx + 1, self.line_of(max(ext.end, start)))
        parent = self.parent()
        qualified = f"{parent.name}.{name}" if parent else name
        nested_in_function = any(b.kind == "function" for b in self.stack)
        visible = public and not nested_in_function and (parent is None or parent.public)
        first = idx + 1
        while first > 1 and self.lines[first - 2].strip().startswith("@"):  # decorators and annotations
            first -= 1
        header = _header_text(self.text, start, ext.header_end) if ext.complete and kind != "value" else None
        self.found.append(Found(qualified, first, end_line, header, visible))
        if ext.body or kind == "function":
            block = _Block(kind, end_line, qualified, visible)
            self.stack.append(block)
            return block
        return None

    def context(self, idx: int) -> str:
        while self.stack and self.stack[-1].end < idx + 1:
            self.stack.pop()
        return self.stack[-1].kind if self.stack else "module"

    def read(self) -> list[Found]:
        for idx, line in enumerate(self.lines):
            if not line.strip():
                continue
            where = self.context(idx)
            indented = line[:1] in " \t"
            if where == "module":
                if not self.top(idx, line) and indented:
                    self.member(idx, line)  # a snippet: a member cut out of its class
            elif where in self.member_kinds:
                self.member(idx, line)
            else:
                self.statement(idx, line)
        return self.found

    def top(self, idx: int, line: str) -> bool:
        raise NotImplementedError

    def member(self, idx: int, line: str) -> bool:
        raise NotImplementedError

    def statement(self, idx: int, line: str) -> bool:
        return False


# --------------------------------------------------------------------------- TypeScript / JavaScript

_TS_NAME = r"[A-Za-z_$][\w$]*"
_TS_CLASS = re.compile(rf"^\s*(export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?class\s+({_TS_NAME})")
_TS_FUNCTION = re.compile(rf"^\s*(export\s+)?(?:default\s+)?(?:declare\s+)?(?:async\s+)?function\s*\*?\s*({_TS_NAME})")
_TS_TYPE = re.compile(
    rf"^\s*(export\s+)?(?:default\s+)?(?:declare\s+)?(?:const\s+)?(interface|enum|type|namespace|module)\s+({_TS_NAME})"
)
_TS_VARIABLE = re.compile(rf"^\s*(export\s+)?(?:declare\s+)?(?:const|let|var)\s+({_TS_NAME})\b")
_TS_MODIFIERS = r"(?:(?:public|private|protected|static|async|readonly|abstract|override|declare|get|set|accessor)\s+)*"
_TS_METHOD = re.compile(rf"^\s*({_TS_MODIFIERS})\*?\s*(#?{_TS_NAME})\s*\??\s*(?:<[^>]*>\s*)?\(")
_TS_FIELD_FUNCTION = re.compile(
    rf"^\s*({_TS_MODIFIERS})(#?{_TS_NAME})\s*[?!]?\s*(?::[^=]*)?=\s*(?:async\s+)?(?:<[^>]*>\s*)?\("
)
_TS_EXPORT_LIST = re.compile(r"\bexport\s*\{([^}]*)\}")
_CJS_ASSIGN = re.compile(
    rf"^\s*((?:module\.)?exports\.|{_TS_NAME}\.prototype\.)({_TS_NAME})\s*=\s*(?:async\s+)?(?:function\b|\(|{_TS_NAME}\s*=>)"
)
_CJS_EXPORTED = re.compile(rf"\b(?:module\.)?exports\.({_TS_NAME})\s*=\s*({_TS_NAME})\s*;?\s*$", re.M)
_CJS_EXPORT_OBJECT = re.compile(r"\bmodule\.exports\s*=\s*\{([^}]*)\}")
_TS_EXPORT_DEFAULT = re.compile(rf"\bexport\s+default\s+({_TS_NAME})\s*;?\s*$", re.M)
_NOT_NAMES: Final = frozenset(
    ("if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "with", "new", "await",
     "yield", "typeof", "super", "this", "throw", "case", "delete", "void", "import", "export")
)  # fmt: skip


_TS_SIGNATURE = re.compile(rf"^\s*(?:readonly\s+)?({_TS_NAME})\s*\??\s*(?:<[^>]*>\s*)?\(")


class _TypeScript(_Reader):
    lang = "ts"
    member_kinds = frozenset({"class", "interface"})

    def __init__(self, source: str) -> None:
        super().__init__(source)
        self.exported = {
            part.strip().split(" as ")[0].strip()
            for listed in _TS_EXPORT_LIST.findall(self.m)
            for part in listed.split(",")
        } | set(_TS_EXPORT_DEFAULT.findall(self.m))
        self.exported |= {value for _, value in _CJS_EXPORTED.findall(self.m)}  # module.exports.Queue = Queue
        for listed in _CJS_EXPORT_OBJECT.findall(self.m):  # module.exports = { a, b: c }
            self.exported |= {part.split(":")[-1].strip() for part in listed.split(",") if part.strip()}

    def _public(self, export: str | None, name: str) -> bool:
        return bool(export) or name in self.exported

    def top(self, idx: int, line: str) -> bool:
        if m := _TS_CLASS.match(line):
            self.add(m.group(2), idx, "class", self._public(m.group(1), m.group(2)))
            return True
        if m := _TS_FUNCTION.match(line):
            self.add(m.group(2), idx, "function", self._public(m.group(1), m.group(2)))
            return True
        if m := _TS_TYPE.match(line):
            kind = "module" if m.group(2) in ("namespace", "module") else "class"
            block = self.add(m.group(3), idx, kind, self._public(m.group(1), m.group(3)))
            if block is not None and m.group(2) in ("interface", "enum", "type"):
                block.kind = "interface" if m.group(2) == "interface" else "body"  # an enum's members aren't
            return True
        if m := _CJS_ASSIGN.match(line):  # CommonJS: exports.slug = function …, Queue.prototype.push = …
            owner = m.group(1)
            if "prototype" in owner:
                name = owner + m.group(2)
                public = owner.split(".")[0] in self.exported
            else:
                name, public = m.group(2), True
            self.add(name, idx, "function", public)
            return True
        if m := _TS_VARIABLE.match(line):
            name = m.group(2)
            start = self.offsets[idx] + m.end()
            ext = _extent(self.m, start)
            value = self.m[start : ext.header_end + 1]
            function = "=>" in value or re.search(r"=\s*(?:async\s+)?function\b", value) is not None
            if function or (name.isupper() and len(name) > 1):
                self.add(name, idx, "function" if function else "value", self._public(m.group(1), name))
            return True
        return False

    def member(self, idx: int, line: str) -> bool:
        if self.stack and self.stack[-1].kind == "interface":  # method signatures; properties aren't
            if (m := _TS_SIGNATURE.match(line)) and m.group(1) not in _NOT_NAMES:
                self.add(m.group(1), idx, "signature", True)
                return True
            return False
        for pattern, needs_arrow in ((_TS_FIELD_FUNCTION, True), (_TS_METHOD, False)):
            m = pattern.match(line)
            if not m or m.group(2) in _NOT_NAMES:
                continue
            start = self.offsets[idx] + len(line) - len(line.lstrip())
            ext = _extent(self.m, start)
            head = self.m[start : ext.header_end + 2]
            if needs_arrow and "=>" not in head:
                continue
            if not needs_arrow and not ext.body and "):" not in head and "abstract" not in m.group(1):
                continue  # a call statement, not a declaration
            private = "private" in m.group(1).split() or m.group(2).startswith("#")
            self.add(m.group(2), idx, "function", not private)
            return True
        return False

    def statement(self, idx: int, line: str) -> bool:
        if m := _TS_FUNCTION.match(line):
            self.add(m.group(2), idx, "function", False)
            return True
        if m := _TS_CLASS.match(line):
            self.add(m.group(2), idx, "class", False)
            return True
        return False


# --------------------------------------------------------------------------- Go

_GO_FUNC = re.compile(r"^func\s+(?:\(\s*(?:\w+\s+)?\*?\s*([A-Za-z_]\w*)(?:\[[^\]]*\])?\s*\)\s*)?([A-Za-z_]\w*)")
_GO_TYPE = re.compile(r"^type\s+([A-Za-z_]\w*)(?:\[[^\]]*\])?\s*(=\s*)?(\w+)?")
_GO_GROUP = re.compile(r"^(const|var|type)\s*\(")
_GO_VALUE = re.compile(r"^(?:const|var)\s+([A-Za-z_]\w*)")
_GO_GROUP_ITEM = re.compile(r"^\s+([A-Za-z_]\w*)\b")
_GO_INTERFACE_METHOD = re.compile(r"^\s+([A-Za-z_]\w*)\s*\(")


class _Go(_Reader):
    lang = "go"
    member_kinds = frozenset({"interface"})

    def top(self, idx: int, line: str) -> bool:
        if m := _GO_FUNC.match(line):
            if m.group(1):  # a method: Recv.Name, recorded at the top level
                saved, self.stack = self.stack, [_Block("class", 10**9, m.group(1), True)]
                self.add(m.group(2), idx, "function", True)
                self.stack = saved + self.stack[1:]
            else:
                self.add(m.group(2), idx, "function", True)
            return True
        if m := _GO_GROUP.match(line):
            end = self.line_of(_matching_paren(self.m, self.offsets[idx] + line.index("(")))
            for j in range(idx + 1, end - 1):
                item = _GO_GROUP_ITEM.match(self.lines[j])
                if item and _one_level(self.lines[j]):
                    if m.group(1) == "type":
                        self._type(item.group(1), j, self.lines[j])
                    else:
                        self.found.append(Found(item.group(1), j + 1, j + 1, None, True))
            self.stack.append(_Block("body", end, None, True))
            return True
        if m := _GO_TYPE.match(line):
            self._type(m.group(1), idx, line)
            return True
        if m := _GO_VALUE.match(line):
            self.found.append(
                Found(m.group(1), idx + 1, self.line_of(_extent(self.m, self.offsets[idx]).end), None, True)
            )
            return True
        return False

    def _type(self, name: str, idx: int, line: str) -> None:
        block = self.add(name, idx, "class", True, at=len(line) - len(line.lstrip()))
        if block is not None:
            block.kind = "interface" if re.search(r"\binterface\s*\{", line) else "body"

    def member(self, idx: int, line: str) -> bool:
        if (m := _GO_INTERFACE_METHOD.match(line)) and self.stack and self.stack[-1].kind == "interface":
            self.add(m.group(1), idx, "signature", True)
            return True
        return False


def _one_level(line: str) -> bool:
    """Indented once (a tab, or up to four spaces): an item of a ``const (`` group, not something inside one."""
    indent = line[: len(line) - len(line.lstrip())]
    return indent == "\t" or (indent.strip(" ") == "" and 0 < len(indent) <= 4)


def _matching_paren(m: str, i: int) -> int:
    depth = 0
    for j in range(i, min(len(m), i + MAX_SCAN)):
        if m[j] == "(":
            depth += 1
        elif m[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return len(m) - 1


# --------------------------------------------------------------------------- Java

_JAVA_MODIFIERS = (
    r"(?:(?:@[\w.]+(?:\([^()]*\))?|public|private|protected|static|final|abstract|sealed|non-sealed|strictfp|"
    r"synchronized|native|default|transient)\s+)*"
)
_JAVA_TYPE_DECL = re.compile(rf"^\s*({_JAVA_MODIFIERS})(class|interface|enum|record|@interface)\s+([A-Za-z_]\w*)")
_JAVA_METHOD = re.compile(
    rf"^\s*({_JAVA_MODIFIERS})(?:<[^()]*?>\s+)?(?:([\w.]+(?:<[^()]*?>)?(?:\[\])*)\s+)?([A-Za-z_]\w*)\s*\("
)
_JAVA_COMPACT_CONSTRUCTOR = re.compile(rf"^\s*({_JAVA_MODIFIERS})([A-Z]\w*)\s*\{{")
_JAVA_ANONYMOUS = re.compile(r"\bnew\s+[\w.<>]+\s*\([^;]*\)\s*\{\s*$")
_JAVA_NOT_TYPES: Final = frozenset(("return", "new", "throw", "else", "case", "yield", "assert"))


class _Java(_Reader):
    lang = "java"

    def _type_decl(self, idx: int, line: str) -> bool:
        if m := _JAVA_TYPE_DECL.match(line):
            self.add(m.group(3), idx, "class", "private" not in m.group(1).split())
            return True
        return False

    def top(self, idx: int, line: str) -> bool:
        return self._type_decl(idx, line)

    def member(self, idx: int, line: str) -> bool:
        if self._type_decl(idx, line):
            return True
        owner = self.parent()
        owner_name = owner.name.rsplit(".", 1)[-1] if owner and owner.name else None
        if m := _JAVA_METHOD.match(line):
            kind, name = m.group(2), m.group(3)
            if name in _NOT_NAMES or (kind and kind in _JAVA_NOT_TYPES):
                return False
            if not kind and name != owner_name:
                return False  # only a constructor has no return type
            self.add(name, idx, "function", "private" not in m.group(1).split())
            return True
        if (m := _JAVA_COMPACT_CONSTRUCTOR.match(line)) and m.group(2) == owner_name:
            self.add(m.group(2), idx, "function", "private" not in m.group(1).split())
            return True
        return False

    def statement(self, idx: int, line: str) -> bool:
        if self._type_decl(idx, line):
            return True
        if _JAVA_ANONYMOUS.search(line):
            brace = self.offsets[idx] + line.rindex("{")
            self.stack.append(_Block("class", self.line_of(_matching_brace(self.m, brace)), None, False))
            return True
        return False


_READERS: Final = {"ts": _TypeScript, "go": _Go, "java": _Java}
TS_EXTENSIONS: Final = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")


def language(ext: str) -> str | None:
    if ext in TS_EXTENSIONS:
        return "ts"
    return {".go": "go", ".java": "java"}.get(ext)


def read(source: str, lang: str) -> list[Found]:
    return _READERS[lang](source).read()
