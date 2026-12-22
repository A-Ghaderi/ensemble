"""Semantic overlap between intents.

Do two pieces of planned work collide even though their file scopes don't intersect (e.g. "change
the auth token format" vs "add token refresh to the mobile client")? A *judge* answers that for one
new intent against a list of existing ones.

Three judges ship: :class:`ClaudeJudge` (the Claude API; used when the ``anthropic`` package and
credentials are available and ``ENSEMBLE_SEMANTIC`` is not ``off``), :class:`ClaudeCodeJudge` (the
same question through the ``claude`` CLI and its login; opt in with ``ENSEMBLE_SEMANTIC=claude-code``)
and :func:`lexical_judge`, an identifier-overlap heuristic that needs nothing. Judges never raise: a
failing judge must not break intent declaration. Model judges are ``slow``: the server runs them in the
background and delivers what they find as notifications, so declaring an intent never waits on a model.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import urllib.request
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from typing_extensions import TypedDict

from ..humanize import truncate
from .conflicts import append_only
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
    source: Literal["claude", "model", "lexical"]
    """Who judged: Claude, another model (an OpenAI-compatible endpoint), or the word-overlap heuristic."""


class Judge(Protocol):
    def __call__(self, intent: IntentRecord, others: Sequence[IntentRecord], /) -> list[SemanticOverlap]: ...


def is_slow(judge: Judge) -> bool:
    """Whether *judge* calls a model (seconds), so it must run off the request path."""
    return bool(getattr(judge, "slow", False))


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
    "not a conflict, and neither is adding entries to a shared changelog or release notes. Work marked done has "
    "already landed: report new work that would duplicate it, so its author reuses the landed code. "
    "Work marked inferred was not declared: its title and description are the developer's request to "
    "their coding agent, and its files and signatures are what the agent has written so far. "
    "Signatures are definition headers (no bodies): two pieces of work that define helpers doing the "
    "same thing duplicate each other even under different names. "
    "Severity: high = will almost certainly break or duplicate; medium = likely needs "
    "coordination; low = worth a heads-up. Reasons must be one short sentence naming the shared "
    "concern. Return an empty list when nothing conflicts."
)


def _brief(intent: IntentRecord) -> dict[str, Any]:
    return {
        "id": intent["id"],
        "owner": intent.get("member_name"),
        "title": intent.get("title"),
        "description": truncate(intent.get("description"), 800),
        "files": [p for p in intent.get("scope") or [] if not append_only(p)][:15],  # changelogs aren't overlap
        "symbols": (intent.get("symbols") or [])[:15],
        "signatures": (intent.get("signatures") or [])[:15],
        "inferred": bool(intent.get("implicit")),
        "status": intent.get("status"),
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

    slow = True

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


class ClaudeCodeJudge:
    """:class:`ClaudeJudge`'s question, asked through the ``claude`` CLI (Claude Code) and its login.

    For people who run Claude Code but have no API key. The model gets no tools, no MCP servers and no
    settings, so teammates' text in an intent can at worst produce a wrong verdict. It uses the Claude
    Code login of the machine running the server: meant for a server on your own machine.
    """

    slow = True

    def __init__(self, binary: str, model: str | None = None, timeout: float = 90.0) -> None:
        self.binary = binary
        self.model = model or os.environ.get("ENSEMBLE_JUDGE_MODEL", DEFAULT_MODEL)
        self.timeout = timeout

    def command(self, payload: str) -> list[str]:
        return [
            self.binary,
            "-p",
            payload,
            "--system-prompt",
            _SYSTEM,
            "--json-schema",
            json.dumps(_SCHEMA),
            "--output-format",
            "json",
            "--model",
            self.model,
            "--effort",
            "low",
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--no-session-persistence",
            "--disable-slash-commands",
        ]

    def __call__(self, intent: IntentRecord, others: Sequence[IntentRecord]) -> list[SemanticOverlap]:
        if not others:
            return []
        candidates = list(others[:MAX_CANDIDATES])
        payload = json.dumps({"new_work": _brief(intent), "existing_work": [_brief(o) for o in candidates]})
        result: list[SemanticOverlap] | None = None
        try:
            done = subprocess.run(
                self.command(payload),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
                cwd=os.path.expanduser("~"),
            )
            reply = json.loads(done.stdout) if done.returncode == 0 else {}
            if isinstance(reply, dict) and not reply.get("is_error"):
                result = _parse(json.dumps(reply.get("structured_output")), {o["id"] for o in candidates})
            else:
                log.warning("semantic judge (claude CLI) failed: exit %s %s", done.returncode, done.stderr[-300:])
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            log.warning("semantic judge (claude CLI) failed (%s); using lexical heuristic", error)
        return lexical_judge(intent, others) if result is None else result


class OpenAICompatibleJudge:
    """The same question through any OpenAI-compatible chat endpoint: a local model (Ollama, LM Studio,
    vLLM, llama.cpp's server) keeps intents on your own machines.

    ``ENSEMBLE_JUDGE_URL`` is the API base (``http://localhost:11434/v1`` for Ollama),
    ``ENSEMBLE_JUDGE_MODEL`` the model name and ``ENSEMBLE_JUDGE_KEY`` an optional bearer token. Asks for
    JSON that matches the schema; servers that ignore the schema still get the format in the prompt.
    """

    slow = True

    def __init__(self, base_url: str, model: str, api_key: str = "", timeout: float = 60.0) -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def body(self, payload: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": _SYSTEM + " Answer with JSON only: " + json.dumps(_SCHEMA)},
                {"role": "user", "content": payload},
            ],
            "response_format": {"type": "json_schema", "json_schema": {"name": "overlaps", "schema": _SCHEMA}},
        }

    def __call__(self, intent: IntentRecord, others: Sequence[IntentRecord]) -> list[SemanticOverlap]:
        if not others:
            return []
        candidates = list(others[:MAX_CANDIDATES])
        payload = json.dumps({"new_work": _brief(intent), "existing_work": [_brief(o) for o in candidates]})
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(  # noqa: S310 (an operator-configured URL)
            self.url, data=json.dumps(self.body(payload)).encode(), headers=headers, method="POST"
        )
        result: list[SemanticOverlap] | None = None
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                reply = json.loads(response.read())
            content = reply["choices"][0]["message"]["content"]
            result = _parse(_json_part(str(content)), {o["id"] for o in candidates})
            if result is None:
                log.warning("semantic judge (%s) gave no usable JSON", self.model)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            log.warning("semantic judge (%s) failed (%s); using lexical heuristic", self.url, error)
        if result is not None:
            for overlap in result:
                overlap["source"] = "model"
        return lexical_judge(intent, others) if result is None else result


def _json_part(text: str) -> str:
    """The JSON object in a reply that may wrap it in a code fence or a sentence (small local models do)."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text


# --------------------------------------------------------------------------- selection


def _has_credentials() -> bool:
    return bool(
        os.environ.get("ANTHROPIC_API_KEY")
        or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        or os.path.isdir(os.path.expanduser("~/.config/anthropic"))
    )


def default_judge() -> Judge:
    """The best judge available: ``ENSEMBLE_SEMANTIC`` = ``auto`` (default), ``claude``, ``claude-code``,
    ``openai`` (any OpenAI-compatible endpoint, such as a local model) or ``off``. ``auto`` uses the Claude
    API when credentials are present, never the CLI (whose login is a person's, not a server's)."""
    mode = os.environ.get("ENSEMBLE_SEMANTIC", "auto").lower()
    if mode in ("off", "lexical", "0", "false"):
        return lexical_judge
    if mode == "openai":
        url, model = os.environ.get("ENSEMBLE_JUDGE_URL", ""), os.environ.get("ENSEMBLE_JUDGE_MODEL", "")
        if not (url and model):
            log.warning("ENSEMBLE_SEMANTIC=openai needs ENSEMBLE_JUDGE_URL and ENSEMBLE_JUDGE_MODEL; lexical")
            return lexical_judge
        return OpenAICompatibleJudge(url, model, os.environ.get("ENSEMBLE_JUDGE_KEY", ""))
    if mode == "claude-code":
        binary = os.environ.get("ENSEMBLE_CLAUDE_BIN") or shutil.which("claude")
        if not binary:
            log.warning("ENSEMBLE_SEMANTIC=claude-code but no `claude` on PATH (or ENSEMBLE_CLAUDE_BIN); lexical")
            return lexical_judge
        return ClaudeCodeJudge(binary)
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


__all__ = [
    "DEFAULT_MODEL",
    "ClaudeCodeJudge",
    "ClaudeJudge",
    "Judge",
    "OpenAICompatibleJudge",
    "SemanticOverlap",
    "default_judge",
    "is_slow",
    "lexical_judge",
]
