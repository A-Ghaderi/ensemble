"""The coordination tools an MCP agent can call, as plain synchronous methods (stdlib only).

Each public tool method takes the agent's arguments and returns Markdown for the agent to read; it
never raises for configuration or API problems, so a misbehaving Ensemble server can't break an agent
(fail open). Parameter documentation lives on the signatures as ``Annotated[..., Doc(...)]`` so this
class is the single source of truth for each tool's interface; ``server.py`` turns it into the MCP
schema. Keeping the SDK out of this module makes the tools testable without it.

Session resolution: the process attaches to the member's most recent non-ended session that an agent's
hooks (Claude Code, Codex, …) registered for this directory; if there is none it registers its own session
(``external_id = mcp-<pid>-<host>``, ``agent = $ENSEMBLE_AGENT or "mcp"``). The choice is cached for
:data:`RESOLVE_TTL` seconds so a newer Claude session is picked up, and re-upserting the own session
doubles as a heartbeat.
"""

from __future__ import annotations

import functools
import hashlib
import os
import socket
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Concatenate, Final, Literal, ParamSpec, TypeVar

from ...client import ApiError, Client, Config, Unreachable, git, load_config
from ...domain import BROADCAST_RECIPIENT, INTENT_CLAIM_MODES, IntentClaimMode, IntentStatus
from ...paths import to_repo_pattern
from ...untrusted import with_notice
from . import render
from .render import Payload

RESOLVE_TTL: Final = 60.0
"""Seconds a resolved session is trusted before re-resolving."""

NOT_CONFIGURED: Final = (
    "Ensemble is not configured for this directory (no server/project/token found).\n"
    "Coordination tools are unavailable until the user runs "
    "`ensemble join <server> <project> <join-code> --name <name>` in this repo "
    "(or sets ENSEMBLE_SERVER / ENSEMBLE_PROJECT / ENSEMBLE_TOKEN). `ensemble doctor` diagnoses setup problems. "
    "Tell the user, then continue the task without coordination."
)

_CHECK_ONE_BY_ONE: Final = 5
"""Up to this many files are checked individually (symbol-aware); more go through the batch endpoint."""


@dataclass(frozen=True)
class Doc:
    """Describes a tool parameter to the agent: ``Annotated[str, Doc("...")]``."""

    description: str


Files = Annotated[
    Sequence[str],
    Doc(
        "Repo-relative paths or globs (e.g. `src/app/models.py`, `src/billing/**`); "
        "absolute paths inside the repo are accepted."
    ),
]

P = ParamSpec("P")
T = TypeVar("T")


def _tool(method: Callable[Concatenate[Tools, P], str]) -> Callable[Concatenate[Tools, P], str]:
    """Make a Tools method fail open: configuration check first, and API errors become readable text."""

    @functools.wraps(method)
    def guarded(self: Tools, /, *args: P.args, **kwargs: P.kwargs) -> str:
        if not self.ensure_configured():
            return NOT_CONFIGURED
        try:
            return with_notice(method(self, *args, **kwargs))  # what quoted teammate text is, when there is some
        except ApiError as error:
            return render.api_error(error)

    return guarded


def _clean(values: Sequence[str] | None) -> list[str]:
    """Strip each value and drop empties (symbols, ids)."""
    return [v.strip() for v in values or () if v and v.strip()]


class Tools:
    """Every MCP tool, bound to one checkout. MCP calls tools one at a time, so no locking is needed."""

    def __init__(
        self,
        cfg: Config,
        client: Client | None = None,
        cwd: str | None = None,
        agent: str | None = None,
        external_id: str | None = None,
        clock: Callable[[], float] = time.time,
        reload_config: bool = True,
    ) -> None:
        self.cfg = cfg
        self.cwd = os.path.abspath(cwd or os.getcwd())
        self.client = client or (Client.from_config(cfg) if cfg.complete else None)
        self.agent = agent or os.environ.get("ENSEMBLE_AGENT") or "mcp"
        machine = hashlib.sha256(socket.gethostname().encode()).hexdigest()[:10]  # the name stays here
        self.external_id = external_id or f"mcp-{os.getpid()}-{machine}"
        self.clock = clock
        self._reload_config = reload_config
        self._session: Payload | None = None
        self._session_source: Literal["", "hook", "own"] = ""
        self._resolved_at = 0.0
        self._me: Payload | None = None

    # ------------------------------------------------------------------------------ plumbing

    @property
    def root(self) -> str:
        return self.cfg.root or self.cwd

    @property
    def api(self) -> Client:
        """The configured client; only valid inside a tool call (after :meth:`ensure_configured`)."""
        if self.client is None:
            raise RuntimeError("Ensemble is not configured")
        return self.client

    def ensure_configured(self) -> bool:
        if self.client is not None and self.cfg.complete:
            return True
        if self._reload_config:  # the user may have run `ensemble join` after the agent started
            cfg = load_config(self.cwd)
            if cfg.complete:
                self.cfg = cfg
                self.client = Client.from_config(cfg)
                return True
        return False

    def norm(self, path: str) -> str:
        """Repo-relative POSIX path or glob; absolute paths under the repo root are accepted."""
        return to_repo_pattern(path, self.root)

    def norm_list(self, paths: Sequence[str] | str | None) -> list[str]:
        """Normalize and de-duplicate paths, keeping order. A string may hold several, comma/space separated."""
        if isinstance(paths, str):
            paths = paths.replace(",", " ").split()
        out: list[str] = []
        for raw in paths or ():
            path = self.norm(raw)
            if path and path not in out:
                out.append(path)
        return out

    def me(self) -> Payload:
        if self._me is None:
            self._me = self.api.me()["member"]
        return self._me

    def session_id(self) -> str:
        return str(self.session()["id"])

    def session(self, force: bool = False) -> Payload:
        """Resolve (and cache) the session this MCP process acts for. See the module docstring."""
        now = self.clock()
        if not force and self._session and now - self._resolved_at < RESOLVE_TTL:
            return self._session
        for directory in dict.fromkeys(d for d in (self.root, self.cwd) if d):
            try:
                self._session = self.api.resolve_session(cwd=directory)
            except ApiError as error:
                if isinstance(error, Unreachable) or error.status != 404:
                    raise
            else:
                self._session_source, self._resolved_at = "hook", now
                return self._session
        self._session = self.api.upsert_session(
            external_id=self.external_id, agent=self.agent, cwd=self.root, branch=git.branch(self.root)
        )
        self._session_source, self._resolved_at = "own", now
        return self._session

    def _with_session(self, call: Callable[[str], T]) -> T:
        """Run *call(session_id)*; if the cached session vanished or belongs elsewhere, re-resolve once."""
        try:
            return call(self.session_id())
        except ApiError as error:
            if error.status in (403, 404) and "session" in (error.detail or "").lower():
                return call(str(self.session(force=True)["id"]))
            raise

    def _viewer(self) -> render.Viewer:
        return render.Viewer(str(self.me()["id"]), str(self._session["id"]) if self._session else None)

    # ------------------------------------------------------------------------------ tools

    @_tool
    def team_status(self) -> str:
        sid = self.session_id()
        status = self.api.status()
        try:
            unread = len(self.api.notifications(session_id=sid, mark_delivered=False, limit=50))
        except ApiError:
            unread = 0
        return render.team_status(
            status, self._viewer(), member_name=self.me()["name"], unread=unread, now=self.clock()
        )

    @_tool
    def declare_intent(
        self,
        title: Annotated[str, Doc("Short imperative title, e.g. 'Switch invoice totals to Decimal'.")],
        description: Annotated[
            str,
            Doc(
                "What you will change and why. Name any helper or utility you will write (e.g. 'a byte-size "
                "formatter') and interfaces you will touch: teammates about to write the same are told."
            ),
        ] = "",
        files: Annotated[Sequence[str], Doc("Files/globs you expect to change (repo-relative).")] = (),
        symbols: Annotated[Sequence[str], Doc("Functions/classes you will change, as `Name` or `Class.method`.")] = (),
        claim: Annotated[
            IntentClaimMode,
            Doc("Lease the files: soft (default) warns others, exclusive blocks them, none only announces."),
        ] = "soft",
    ) -> str:
        if claim not in INTENT_CLAIM_MODES:
            return "ERROR: claim must be one of none, soft, exclusive."
        api, scope, wanted = self.api, self.norm_list(files), _clean(symbols)
        # Declare first and claim separately, so a refused exclusive claim never loses the intent.
        result = self._with_session(
            lambda sid: api.declare_intent(
                session_id=sid, title=title, description=description, scope=scope, symbols=wanted, claim_mode="none"
            )
        )
        intent = result["intent"]
        claim_note: str | None = None
        claim_conflicts: Sequence[Payload] = []
        if claim != "none" and scope:
            try:
                claimed = self._with_session(
                    lambda sid: api.claim(
                        session_id=sid, intent_id=intent["id"], patterns=scope, mode=claim, reason=title
                    )
                )
            except ApiError as error:
                if error.status != 409:
                    raise
                claim_note = render.intent_claim_refused(error.detail)
            else:
                claim_note = render.intent_claimed(claimed["claims"], claim)
                claim_conflicts = claimed.get("conflicts") or []
        elif claim != "none":
            claim_note = "No files given, so nothing was claimed. Add files with `update_intent` + `claim`."
        return render.intent_declared(
            intent, result.get("overlaps") or [], claim_note=claim_note, claim_conflicts=claim_conflicts
        )

    @_tool
    def update_intent(
        self,
        intent_id: Annotated[str, Doc("Intent id returned by declare_intent (int_…).")],
        status: Annotated[IntentStatus | None, Doc("New status.")] = None,
        description: Annotated[str | None, Doc("New description.")] = None,
        files: Annotated[Sequence[str] | None, Doc("Replace the intent's files/globs.")] = None,
        symbols: Annotated[Sequence[str] | None, Doc("Replace the intent's symbols.")] = None,
    ) -> str:
        changes: dict[str, Any] = {}
        if status:
            changes["status"] = status
        if description is not None:
            changes["description"] = description
        if files is not None:
            changes["scope"] = self.norm_list(files)
        if symbols is not None:
            changes["symbols"] = _clean(symbols)
        if not changes:
            return "Nothing to update: pass status, description, files or symbols."
        result = self.api.update_intent(intent_id, **changes)
        return render.intent_updated(result["intent"], result.get("overlaps") or [], files_changed=files is not None)

    @_tool
    def complete_intent(
        self,
        intent_id: Annotated[str, Doc("Intent id (int_…).")],
        summary: Annotated[str, Doc("One or two lines: what changed (shared with the team).")],
        handoff_note: Annotated[
            str, Doc("Anything the next person must know: follow-ups, caveats, changed interfaces.")
        ] = "",
    ) -> str:
        held = [c["pattern"] for c in self.api.list_claims() if c.get("intent_id") == intent_id]
        note = summary.strip()
        if handoff_note.strip():
            note = f"{note}\n\nHandoff: {handoff_note.strip()}" if note else handoff_note.strip()
        result = self.api.update_intent(intent_id, status="done", handoff_note=note or None)
        return render.intent_completed(result["intent"], held)

    @_tool
    def check_conflicts(
        self,
        files: Files,
        symbols: Annotated[
            Sequence[str], Doc("Optional functions/classes you will touch, for symbol-level checks.")
        ] = (),
    ) -> str:
        api, paths, wanted = self.api, self.norm_list(files), _clean(symbols)
        if not paths:
            return "ERROR: pass at least one file path."
        results: list[Payload]
        if len(paths) <= _CHECK_ONE_BY_ONE:

            def check(path: str) -> Payload:
                return self._with_session(lambda sid: api.check(path, wanted, session_id=sid, notify=False))

            results = [check(path) for path in paths]
        else:
            results = list(self._with_session(lambda sid: api.check_batch(paths, session_id=sid))["results"].values())
        return render.check_results(results)

    @_tool
    def claim(
        self,
        files: Files,
        exclusive: Annotated[bool, Doc("True blocks others' edits (use sparingly); False only warns them.")] = False,
        reason: Annotated[str, Doc("Why you need these files (shown to others).")] = "",
        ttl_minutes: Annotated[float | None, Doc("Lease length in minutes (default 120).")] = None,
        symbol: Annotated[str | None, Doc("Limit the claim to one symbol (`Name` or `Class.method`).")] = None,
    ) -> str:
        api, patterns = self.api, self.norm_list(files)
        if not patterns:
            return "ERROR: pass at least one file path or glob."
        mode = "exclusive" if exclusive else "soft"
        try:
            result = self._with_session(
                lambda sid: api.claim(
                    session_id=sid,
                    patterns=patterns,
                    mode=mode,
                    reason=reason or None,
                    ttl_minutes=ttl_minutes,
                    symbol=symbol or None,
                )
            )
        except ApiError as error:
            if error.status != 409:
                raise
            return render.claim_refused(error.detail)
        return render.claims_taken(result["claims"], result.get("conflicts") or [], mode=mode, now=self.clock())

    @_tool
    def release(
        self,
        files: Annotated[Sequence[str], Doc("Claimed patterns to release (exactly as claimed).")] = (),
        claim_ids: Annotated[Sequence[str], Doc("Claim ids (clm_…) to release.")] = (),
    ) -> str:
        api, patterns, ids = self.api, self.norm_list(files), [c for c in claim_ids or () if c]
        if patterns or ids:
            result = api.release(patterns=patterns or None, claim_ids=ids or None)
        else:
            result = self._with_session(lambda sid: api.release(session_id=sid))
        released = result.get("released", 0)
        if released:
            return f"Released {released} claim(s)."
        viewer = self._viewer()
        return render.nothing_released([c for c in api.list_claims() if viewer.owns(c) and c.get("source") != "auto"])

    @_tool
    def send_message(
        self,
        to: Annotated[str, Doc('Member name, or "all" for everyone.')],
        body: Annotated[str, Doc("The message (concise, actionable).")],
    ) -> str:
        api, recipient = self.api, to.strip().lstrip("@") or BROADCAST_RECIPIENT
        result = self._with_session(lambda sid: api.send_message(recipient, body, session_id=sid))
        target = "everyone" if recipient.lower() in (BROADCAST_RECIPIENT, "*") else recipient
        return (
            f"Message sent to {target} ({result.get('notifications', 0)} recipient(s)). "
            "It will appear in their agent's context on its next step."
        )

    @_tool
    def inbox(self) -> str:
        api = self.api
        notes = self._with_session(lambda sid: api.notifications(session_id=sid, mark_delivered=True, limit=50))
        return render.inbox(notes, self.clock())

    @_tool
    def request_handoff(
        self,
        path: Annotated[str, Doc("The claimed file you need.")],
        message: Annotated[str, Doc("Why you need it / what you plan to change.")] = "",
    ) -> str:
        api, target = self.api, self.norm(path)
        if not target:
            return "ERROR: pass a file path."
        try:
            result = self._with_session(lambda sid: api.request_handoff(target, message, session_id=sid))
        except ApiError as error:
            if error.status == 404:
                return (
                    f"Nobody else holds a claim on `{target}` — no handoff needed; you may proceed "
                    "(check_conflicts to be sure)."
                )
            raise
        return render.handoff_requested(target, result.get("notified") or [])

    @_tool
    def record_decision(
        self,
        title: Annotated[str, Doc("The rule, stated as an instruction, e.g. 'All money amounts use Decimal'.")],
        body: Annotated[str, Doc("Rationale and details.")] = "",
        tags: Annotated[Sequence[str], Doc("Optional tags, e.g. ['billing', 'api'].")] = (),
    ) -> str:
        return render.decision_recorded(self.api.record_decision(title, body, list(tags)))

    @_tool
    def list_decisions(
        self,
        query: Annotated[str, Doc("Optional text to search titles, bodies and tags.")] = "",
    ) -> str:
        rows = self.api.list_decisions(q=query.strip() or None)
        return render.decisions(rows, query, self.clock())

    @_tool
    def rate_warning(
        self,
        ref: Annotated[str, Doc("The warning's reference, as shown with it: w12 or n34.")],
        useful: Annotated[bool, Doc("False when the warning was wrong, stale or not worth the interruption.")],
        reason: Annotated[str, Doc("One sentence: why (e.g. 'sara's change is in a different function').")] = "",
    ) -> str:
        result = self.api.rate_warning(ref.strip(), useful, reason)
        verdict = "useful" if result.get("useful") else "not useful"
        return f"Thanks: warning {result.get('ref')} recorded as {verdict}. The team sees how often warnings miss."

    @_tool
    def file_history(
        self,
        path: Annotated[str, Doc("Repo-relative file path.")],
    ) -> str:
        target = self.norm(path)
        if not target:
            return "ERROR: pass a file path."
        history = self.api.file_history(target)
        return render.file_history(history, self._viewer(), self.clock())
