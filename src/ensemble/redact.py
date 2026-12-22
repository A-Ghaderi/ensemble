"""Remove credentials from free text before it is shared with the team (stdlib only).

Prompts become a session's "focus", and messages, intents and decisions are shown to every
teammate and their agents. People paste keys into prompts; this keeps those keys on the machine
(hooks redact before sending) and out of the database (the server redacts again on the way in).

Patterns are deliberately specific (known key formats, ``key = value`` assignments to
secret-sounding names, credentials in URLs, PEM blocks) so that ordinary prose and code
identifiers pass through untouched.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Mapping
from typing import Final

MARK: Final = "[redacted]"

_KNOWN_FORMATS: Final = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
    r"\bsk-ant-[A-Za-z0-9_\-]{16,}",  # Anthropic
    r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_\-]{20,}",  # OpenAI and similar
    r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}",  # Stripe
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",  # GitHub tokens
    r"\bgithub_pat_[A-Za-z0-9_]{40,}",
    r"\bglpat-[A-Za-z0-9_\-]{20,}",  # GitLab
    r"\bxox[abposr]-[A-Za-z0-9\-]{10,}",  # Slack
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",  # AWS access key id
    r"\bAIza[0-9A-Za-z_\-]{35}\b",  # Google API key
    r"\bens_[A-Za-z0-9_\-]{20,}",  # Ensemble member tokens
    r"\badm_[A-Za-z0-9_\-]{16,}",  # Ensemble admin tokens
    r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}",  # JWT
    r"\bnpm_[A-Za-z0-9]{30,}",
    r"\bhf_[A-Za-z0-9]{30,}",  # Hugging Face
)
_KNOWN = "|".join(f"(?:{p})" for p in _KNOWN_FORMATS)

# password=hunter2, "api_key": "abc123…", export AWS_SECRET_ACCESS_KEY=…, Authorization: Bearer …
_ASSIGNMENT = r"""(?ix)
    (?P<name>
        \b[\w.\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|access[_\-]?key|private[_\-]?key|
        client[_\-]?secret|authorization|credentials?)[\w.\-]*
        ["']?\s*(?:=|:|=>)\s*
        (?:bearer\s+|basic\s+)?
    )
    (?P<quote>["']?)
    (?P<value>[^\s"'`,;]{6,})
    """
_URL_CREDENTIALS = r"(?i)\b([a-z][a-z0-9+.\-]*://)([^\s:/@]+):([^\s/@]+)@"

# assignments whose value is plainly not a secret (code, placeholders)
_NOT_A_VALUE = re.compile(
    r"(?i)^(?:\$\{?\w+\}?|<[^>]*>|\*+|x+|none|null|true|false|undefined|os\.environ.*|process\.env.*)$"
)


def _secret_shaped(value: str) -> bool:
    """Secrets mix letters and digits (``hunter2``, ``a8f…``) or are long; ``100000``/``gpt_model`` are not."""
    has_letter = any(c.isalpha() for c in value)
    has_digit = any(c.isdigit() for c in value)
    return (has_letter and has_digit) or (len(value) >= 20 and has_letter)


def _assignment(match: re.Match[str]) -> str:
    value = match.group("value")
    if _NOT_A_VALUE.match(value) or "(" in value or not _secret_shaped(value):
        return match.group(0)
    return f"{match.group('name')}{match.group('quote')}{MARK}"


def redact(text: str | None) -> str:
    """*text* with anything that looks like a credential replaced by ``[redacted]``."""
    if not text:
        return ""
    known, url_credentials, assignment = _compiled()
    out = known.sub(MARK, text)
    out = url_credentials.sub(lambda m: f"{m.group(1)}{m.group(2)}:{MARK}@", out)
    return assignment.sub(_assignment, out)


@functools.cache
def _compiled() -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str]]:
    """Compiled on first use, so hooks that have nothing to redact don't pay for it (~1 ms)."""
    return re.compile(_KNOWN), re.compile(_URL_CREDENTIALS), re.compile(_ASSIGNMENT)


def has_secret(text: str | None) -> bool:
    return bool(text) and redact(text) != text


# --------------------------------------------------------------------------- prompts as a session's focus

SHARE_LEVELS: Final = ("task", "full", "off")
"""What a prompt shares (the ``share_prompts`` pref): its task sentence (default), up to 1000 characters
of it, or nothing."""
TASK_CHARS: Final = 200
FULL_CHARS: Final = 1000
_PREAMBLE: Final = re.compile(
    r"(?i)^\s*(?:you are|you're|act as|pretend|as an? \w+ (?:engineer|developer)|hi|hello|hey)\b"
)
_LABEL: Final = re.compile(
    r"(?i)^[#>*\s]*(?:(?:your|the|my|this|current)\s+)?(?:issue|task|bug|ticket|request|goal|problem|job|"
    r"assignment|story|todo|what to do)(?:\s+(?:is|to fix|to do))?\s*:?$"
)
"""A line that introduces the task ("Your issue:", "## Task"): the work is what follows it."""
_SENTENCE: Final = re.compile(r"(?<=[.!?])\s+")
_BLOCK: Final = re.compile(r"\n\s*\n|\n(?=\s*(?:[#>*-]|\d+[.)])\s)")
"""Paragraphs, headings and list items: a single line break inside a paragraph only wraps a sentence."""
_PERSONAL: Final = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"\bhttps?://\S+"), "[url]"),
    (re.compile(r"(?:/Users|/home|[A-Za-z]:\\Users)[/\\][^/\\\s]+"), "~"),
    (re.compile(r"\b\d{6,}\b"), "[number]"),
)


def share_level(pref: object) -> str:
    """The ``share_prompts`` pref as a level. ``True`` was the stored default before levels existed, so
    it means the new default, ``task``; ``False`` means ``off``."""
    if pref is False or pref == "off":
        return "off"
    return "full" if pref == "full" else "task"


def task_of(prompt: str) -> str:
    """The sentence of *prompt* that says what the work is: the first one after a label such as "Your
    issue:" or "## Task" if there is one, else the first that isn't a greeting or a role ("You are …"),
    on one line, at most :data:`TASK_CHARS`. Pasted logs and code after it stay here."""
    blocks = [" ".join(b.split()) for b in _BLOCK.split(prompt.strip())]
    parts = [p.strip() for b in blocks for p in _SENTENCE.split(b) if p.strip()]
    labelled = next((i for i, p in enumerate(parts[:-1]) if _LABEL.match(p)), None)
    if labelled is not None:  # context first, then "Your issue:": the setting isn't the work
        parts = parts[labelled + 1 :]
    task = next((p for p in parts if not _PREAMBLE.match(p) and not p.endswith(":")), parts[0] if parts else "")
    task = " ".join(task.split()).lstrip("#> ").strip()
    return task if len(task) <= TASK_CHARS else task[: TASK_CHARS - 1].rstrip() + "…"


def mask_personal(text: str) -> str:
    """Email addresses, URLs, home-folder names and long numbers (ids, phone numbers) masked."""
    for pattern, mark in _PERSONAL:
        text = pattern.sub(mark, text)
    return text


def shared_focus(prompt: str, pref: object) -> str | None:
    """What of *prompt* becomes the session's focus under the ``share_prompts`` pref (``None``: nothing).
    Secrets are always removed; at ``task``, personal details too."""
    level = share_level(pref)
    if level == "off" or not prompt.strip():
        return None
    if level == "full":
        text = " ".join(redact(prompt).split())
        return text[:FULL_CHARS]
    return mask_personal(redact(task_of(prompt))) or None


def shared_interface(changes: Iterable[Mapping[str, str | None]], headers: bool) -> list[dict[str, str | None]]:
    """Interface changes as they leave this machine: the symbol always, header lines redacted, and
    left empty when *headers* (``share_signatures``) is off. ``after`` stays ``None`` for a removal."""
    out: list[dict[str, str | None]] = []
    for c in changes:
        after = c.get("after")
        kind = c.get("kind") or ("removed" if after is None else "changed")
        out.append(
            {
                "symbol": c.get("symbol") or "",
                "kind": kind,
                "before": redact(c.get("before") or "") if headers else "",
                "after": None if after is None else (redact(after) if headers else ""),
            }
        )
    return out
