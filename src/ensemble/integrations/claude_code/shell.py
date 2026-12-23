"""Which files a shell command would write, read from its text (for checking before it runs).

Agents change files from the shell too (``sed -i``, ``cat > f <<EOF``, ``python -c``), and those edits
skipped the pre-edit check. This module is small on purpose: the hook runs it for every shell command,
and most write nothing.
"""

from __future__ import annotations

import re
import shlex
from typing import Final

__all__ = ["SHELL_TOOL", "shell_write_targets"]

SHELL_TOOL: Final = "Bash"
"""Claude Code's shell tool."""


_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\b", re.DOTALL)
_PY_WRITE = re.compile(
    r"""open\(\s*(?:f?r?['"])([^'"]+)['"]\s*,\s*['"][wax]"""
    r"""|Path\(\s*['"]([^'"]+)['"]\s*\)\s*\.\s*write_(?:text|bytes)"""
)
_OPERATORS = frozenset({";", "&&", "||", "|", "&", "|&", ";;", "(", ")"})
_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>"})
_IN_PLACE = frozenset({"sed", "perl"})
MAX_SHELL_TARGETS = 8


def _tokens(command: str) -> list[str]:
    """Shell words and operators, quotes respected (a heredoc's body is only the command's input)."""
    text = _HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    try:
        return list(lexer)
    except ValueError:  # an unclosed quote: no reliable reading (a missed check is still recorded later)
        return []


def _in_place_files(words: list[str]) -> list[str]:
    """Files ``sed -i`` / ``perl -i`` edit: the arguments after the script (or after ``-e``/``-f``)."""
    if not any(w.startswith(("-i", "--in-place", "-pi", "-ni")) for w in words[1:]):
        return []
    rest, script_given = [], False
    args = iter(words[1:])
    for word in args:
        if word in ("-e", "-f", "--expression", "--file"):
            next(args, None)
            script_given = True
        elif not word.startswith("-"):
            rest.append(word)
    return rest if script_given else rest[1:]


def shell_write_targets(command: str) -> list[str]:
    """Files a shell command would write, as far as its text shows: ``sed -i``/``perl -i`` targets,
    ``>``/``>>`` redirects (heredocs too), ``tee``, the destination of ``cp``/``mv``, and
    ``open(..., "w")``/``Path(...).write_text`` in inline Python. A best effort, for warning before the
    command runs: whatever it misses is still recorded once the file changes (the daemon sees it)."""
    found: list[str] = [m.group(1) or m.group(2) for m in _PY_WRITE.finditer(command)]
    commands: list[list[str]] = [[]]
    tokens = _tokens(command)
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in _OPERATORS:
            commands.append([])
        elif token in _REDIRECTS:
            if i + 1 < len(tokens) and tokens[i + 1] not in _OPERATORS:
                found.append(tokens[i + 1])
            i += 1
        elif token in (">&", "<", "<<", "<<<", "<&"):
            i += 1  # its operand is a descriptor or the command's input
        else:
            commands[-1].append(token)
        i += 1
    for simple in commands:
        words = simple[:-1] if simple and simple[-1].isdigit() else simple  # the fd of a redirect (`2> f`)
        while words and "=" in words[0] and not words[0].startswith("-"):  # VAR=value command
            words = words[1:]
        if not words:
            continue
        tool = words[0].rsplit("/", 1)[-1]
        operands = [w for w in words[1:] if not w.startswith("-")]
        if tool in _IN_PLACE:
            found += _in_place_files(words)
        elif tool == "tee":
            found += operands
        elif tool in ("cp", "mv", "install") and len(operands) >= 2:
            found.append(operands[-1])
    out: list[str] = []
    for path in found:
        if path and path not in out and not path.startswith(("/dev/", "&")) and not set(path) & set("$*?`"):
            out.append(path)
    return out[:MAX_SHELL_TARGETS]
