"""Semantic overlap between intents.

Do two pieces of planned work collide even though their file scopes don't intersect (e.g. "change
the auth token format" vs "add token refresh to the mobile client")? A *judge* answers that for one
new intent against a list of existing ones.

Two judges ship: :class:`ClaudeJudge` (used when the ``anthropic`` package and credentials are
available and ``ENSEMBLE_SEMANTIC`` is not ``off``) and :func:`lexical_judge`, an identifier-overlap
heuristic that needs nothing. Judges never raise: a failing judge must not break intent declaration.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from typing_extensions import TypedDict

from ..humanize import truncate
from .records import IntentRecord

if TYPE_CHECKING:
    import anthropic

log = logging.getLogger("ensemble.semantic")

DEFAULT_MODEL: Final = "claude-opus-5-5"
MAX_CANDIDATES: Final = 25
"""Existing intents sent to the model in one call (most recent first)."""

JudgeSeverity = Literal["low", "medium", "high"]


class SemanticOverlap(TypedDict):
    intent_id: str
    severity: JudgeSeverity
    reason: str
    source: Literal["claude", "lexical"]


class Judge(Protocol):
    def __call__(self, intent: IntentRecord, others: Sequence[IntentRecord], /) -> list[SemanticOverlap]: ...


# --------------------------------------------------------------------------- lexical heuristic

_STOP_WORDS: Final = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "from",
        "by",
        "at",
        "is",
        "are",
        "be",
        "this",
        "that",
        "it",
        "as",
        "into",
        "via",
        "add",
        "adds",
        "added",
        "update",
        "updates",
        "updated",
        "fix",
        "fixes",
        "fixed",
        "make",
        "change",
        "changes",
        "new",
        "use",
        "using",
        "support",
        "implement",
        "refactor",
        "code",
        "file",
        "files",
        "function",
        "functions",
        "test",
        "tests",
        "module",
        "modules",
        "feature",
        "work",
        "working",
        "should",
        "will",
        "we",
        "our",
    ]
)
_MIN_SHARED_TERMS: Final = 2
_MIN_SCORE: Final = 0.34
_MEDIUM_SCORE: Final = 0.6


def _terms(text: str) -> set[str]:
    """Content words, with camelCase split so ``parseToken`` ~ ``token_parser``."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    words = re.findall(r"[A-Za-z][A-Za-z0-9]+", text.lower())
    return {w.rstrip("s") for w in words if w not in _STOP_WORDS and len(w) > 2}


def _describe(intent: IntentRecord) -> str:
    return " ".join([intent.get("title") or "", intent.get("description") or "", " ".join(intent.get("symbols") or [])])


def lexical_judge(intent: IntentRecord, others: Sequence[IntentRecord]) -> list[SemanticOverlap]:
    mine = _terms(_describe(intent))
    if not mine:
        return []
    found: list[SemanticOverlap] = []
    for other in others:
        theirs = _terms(_describe(other))
        if not theirs:
            continue
        common = mine & theirs
        score = len(common) / min(len(mine), len(theirs))
        if len(common) >= _MIN_SHARED_TERMS and score >= _MIN_SCORE:
            found.append(
                {
                    "intent_id": other["id"],
                    "severity": "medium" if score >= _MEDIUM_SCORE else "low",
                    "reason": f"Both mention {', '.join(sorted(common)[:5])}.",
                    "source": "lexical",
                }
            )
    return found


# --------------------------------------------------------------------------- Claude

_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "overlaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "intent_id": {"type": "string"},
                    "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                    "reason": {"type": "string"},
                },
                "required": ["intent_id", "severity", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["overlaps"],
    "additionalProperties": False,
}

_SYSTEM: Final = (
    "You review planned software changes by different developers working concurrently in the same "
    "repository. Report only pairs where the NEW work and an EXISTING piece of work are likely to "
    "conflict: they change the same behaviour, the same interface/contract/schema, one changes "
    "something the other depends on, or they duplicate each other. Unrelated work in the same area is "
    "not a conflict. Severity: high = will almost certainly break or duplicate; medium = likely needs "
    "coordination; low = worth a heads-up. Reasons must be one short sentence naming the shared "
    "concern. Return an empty list when nothing conflicts."
)


def _brief(intent: IntentRecord) -> dict[str, Any]:
    return {
        "id": intent["id"],
        "owner": intent.get("member_name"),
        "title": intent.get("title"),
        "description": truncate(intent.get("description"), 800),
        "files": (intent.get("scope") or [])[:15],
        "symbols": (intent.get("symbols") or [])[:15],
    }


def _parse(text: str, known_ids: set[str]) -> list[SemanticOverlap] | None:
    """Validated overlaps from the model's JSON, or ``None`` if it is unusable."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    overlaps = data.get("overlaps") if isinstance(data, dict) else None
    if not isinstance(overlaps, list):
        return None
    return [
        {"intent_id": o["intent_id"], "severity": o["severity"], "reason": str(o.get("reason", "")), "source": "claude"}
        for o in overlaps
        if isinstance(o, dict) and o.get("intent_id") in known_ids and o.get("severity") in ("low", "medium", "high")
    ]


class ClaudeJudge:
    """Asks Claude which existing intents the new one is likely to collide with."""

    def __init__(self, model: str | None = None, timeout: float = 12.0) -> None:
        import anthropic  # noqa: PLC0415 (optional dependency: `pip install ensemble[semantic]`)

        self._anthropic = anthropic
        self.model = model or os.environ.get("ENSEMBLE_JUDGE_MODEL", DEFAULT_MODEL)
        self.client: anthropic.Anthropic = anthropic.Anthropic(timeout=timeout, max_retries=1)

    def __call__(self, intent: IntentRecord, others: Sequence[IntentRecord]) -> list[SemanticOverlap]:
        if not others:
            return []
        try:
            result = self._ask(intent, others)
        except Exception as error:  # contract: never raise
            log.warning("semantic judge failed (%s); using lexical heuristic", error)
            result = None
        return lexical_judge(intent, others) if result is None else result

    def _ask(self, intent: IntentRecord, others: Sequence[IntentRecord]) -> list[SemanticOverlap] | None:
        candidates = list(others[:MAX_CANDIDATES])
        payload = {"new_work": _brief(intent), "existing_work": [_brief(o) for o in candidates]}
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=2048,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": _SCHEMA}},
                system=_SYSTEM,
                messages=[{"role": "user", "content": json.dumps(payload)}],
            )
        except self._anthropic.APIStatusError as error:
            log.warning("semantic judge API error %s: %s", error.status_code, error.message)
            return None
        except self._anthropic.APIConnectionError as error:
            log.warning("semantic judge connection error: %s", error)
            return None
        if response.stop_reason == "refusal":
            return None
        text = next((block.text for block in response.content if block.type == "text"), "")
        return _parse(text, {o["id"] for o in candidates})


# --------------------------------------------------------------------------- selection


def _has_credentials() -> bool:
    return bool(
        os.environ.get("ANTHROPIC_API_KEY")
        or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        or os.path.isdir(os.path.expanduser("~/.config/anthropic"))
    )


def default_judge() -> Judge:
    """The best judge available: ``ENSEMBLE_SEMANTIC`` = ``auto`` (default), ``claude`` or ``off``."""
    mode = os.environ.get("ENSEMBLE_SEMANTIC", "auto").lower()
    if mode in ("off", "lexical", "0", "false"):
        return lexical_judge
    try:
        import anthropic  # noqa: F401, PLC0415 (probe for the optional dependency)
    except ImportError:
        return lexical_judge
    if mode == "auto" and not _has_credentials():
        return lexical_judge
    try:
        return ClaudeJudge()
    except Exception as error:  # credential resolution problems etc.
        log.warning("semantic judge unavailable (%s); using lexical heuristic", error)
        return lexical_judge


__all__ = ["DEFAULT_MODEL", "ClaudeJudge", "Judge", "SemanticOverlap", "default_judge", "lexical_judge"]
