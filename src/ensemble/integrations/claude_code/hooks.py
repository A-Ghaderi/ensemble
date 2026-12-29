"""Claude Code hook handlers that talk to the server (``ensemble hook <event>`` lands here via :mod:`.entry`).

Each invocation reads the hook payload (JSON) from stdin, talks to the Ensemble server and optionally
prints a JSON response on stdout. Guarantees:

* **stdlib only** (plus the stdlib-only ``client``, ``codeintel`` and ``daemon`` link) for fast start-up;
* **fail-open**: unconfigured repo, unreachable server or any internal error → exit 0, no output.
  ``ENSEMBLE_FAIL_MODE=closed`` makes ``pre-tool-use`` deny edits when the server is down;
* **never grants permissions**: we only ever emit ``deny``, ``additionalContext`` or a ``Stop`` block.

When the checkout's daemon runs (see :mod:`ensemble.daemon`), team updates come from its live mirror
instead of an HTTP poll, and edit hooks tell its watcher which edits are theirs.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any, Final, TypeVar

from ...client import approvals, git, ledger
from ...client.config import Config, config_home, load_config
from ...client.errors import ApiError, Unreachable
from ...client.landing import land_settings
from ...codeintel import extract_imports
from ...daemon import gitsync
from ...domain import HOOKED_AGENT, Agent, severity_rank
from ...paths import really_inside, repo_relative
from ...redact import redact, shared_focus, shared_interface
from . import edits, local, shell_edits
from .entry import HookPayload, debug, main, parse_payload
from .events import HookEvent, is_hook_event
from .render import (
    MAX_CONTEXT,
    HookOutput,
    block_output,
    context_output,
    deny_output,
    format_notifications,
    urgent_stop_reason,
)
from .sessions import SessionCache
from .shell import SHELL_TOOL, shell_write_targets

if TYPE_CHECKING:
    from ...client.api import Client

__all__ = [
    "HANDLERS",
    "MAX_CONTEXT",
    "HookContext",
    "HookPayload",
    "context_output",
    "deny_output",
    "format_notifications",
    "main",
    "parse_payload",
    "run",
    "tool_failed",
]

DEFAULT_TIMEOUT: Final = 3.0
TIMEOUTS: Final[Mapping[HookEvent, float]] = {"session-start": 5.0, "pre-tool-use": 2.5}
"""HTTP timeout per event; ``pre-tool-use`` blocks the agent's edit, so it gets the tightest budget."""
GIT_TIMEOUT: Final = 1.0
MAX_FILE_BYTES: Final = 2_000_000
MAX_NOTIFICATIONS: Final = 20
MIN_FOCUS_CHARS: Final = 15
URGENT: Final = "high"
"""Notifications at or above this severity may keep the agent from stopping (``Stop`` hook)."""
STALE_SESSION_STATUSES: Final = (403, 404)
"""Server answers meaning "that session id is not (or no longer) yours": re-register."""

T = TypeVar("T")


def tool_failed(response: object) -> bool:
    """Whether a ``tool_response`` reports failure (then there is no edit to record)."""
    if isinstance(response, Mapping):
        return response.get("success") is False or bool(response.get("error")) or bool(response.get("is_error"))
    if isinstance(response, str):
        return response.lstrip().lower().startswith("error")
    return False


# --------------------------------------------------------------------------- local helpers


def _read_text(path: str) -> str | None:
    """File content for code analysis, or ``None`` if unreadable or too large to analyse quickly."""
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _fail_closed() -> bool:
    return os.environ.get("ENSEMBLE_FAIL_MODE", "open").lower() == "closed"


# --------------------------------------------------------------------------- session mapping


@dataclass
class HookContext:
    """Everything one hook invocation needs: its payload, the project and the session mapping."""

    event: HookEvent
    payload: HookPayload
    cfg: Config
    root: str
    sessions: SessionCache
    agent: Agent = HOOKED_AGENT
    note: dict[str, Any] = field(default_factory=dict)
    """What this invocation did, for the local ledger (``ensemble report``): the edit's path, the check's decision."""

    @classmethod
    def create(cls, event: HookEvent, payload: HookPayload, cfg: Config, agent: Agent = HOOKED_AGENT) -> HookContext:
        return cls(
            event=event,
            payload=payload,
            cfg=cfg,
            root=cfg.root or payload.get("cwd") or os.getcwd(),
            sessions=SessionCache(cfg, str(payload.get("session_id") or "")),
            agent=agent,
        )

    @cached_property
    def client(self) -> Client:
        """The HTTP client, created (and ``urllib`` imported) only when a hook really calls the server:
        with the daemon live, edit and prompt hooks never do."""
        from ...client.api import Client  # noqa: PLC0415

        client = Client.from_config(self.cfg, timeout=TIMEOUTS.get(self.event, DEFAULT_TIMEOUT))
        return client.remember_outages(config_home())

    def register(self) -> str:
        """Upsert the Ensemble session for this Claude session (idempotent server-side)."""
        body: dict[str, Any] = {
            "agent": self.agent,
            "cwd": self.root,
            "branch": git.branch(self.root, timeout=GIT_TIMEOUT),
            "head": git.head(self.root, timeout=GIT_TIMEOUT),
        }
        if self.sessions.claude_session:
            body["external_id"] = self.sessions.claude_session
        session_id = str(self.client.upsert_session(**body)["id"])
        self.sessions.store(session_id)
        return session_id

    def with_session(self, fn: Callable[[str], T]) -> T:
        """Run ``fn(session_id)``; re-register once if a cached session is unknown to the server."""
        session_id = self.sessions.load()
        if not session_id:
            return fn(self.register())
        try:
            return fn(session_id)
        except ApiError as e:
            if e.status not in STALE_SESSION_STATUSES:
                raise
            debug(f"cached session {session_id} rejected ({e}); re-registering")
            self.sessions.drop()
            return fn(self.register())

    def via_daemon(self, action: str, body: dict[str, Any]) -> str | None:
        """Hand a write to the checkout's daemon and read updates from its mirror: no network round trip.

        ``None`` when that isn't possible (no daemon, no known session, inbox offline): then the caller
        talks to the server itself.
        """
        session_id = self.sessions.load()
        if not session_id or not local.send(self.cfg, action, {"session_id": session_id, **body}):
            return None
        notes = local.updates(self.cfg, session_id)
        return format_notifications(notes[:MAX_NOTIFICATIONS]) if notes is not None else self.team_updates(session_id)

    def team_updates(self, session_id: str) -> str:
        """New notifications for the session: from the daemon's live mirror, else from the server."""
        notes = local.updates(self.cfg, session_id)
        if notes is None:
            notes = self.client.notifications(session_id=session_id, mark_delivered=True, limit=MAX_NOTIFICATIONS)
        return format_notifications(notes[:MAX_NOTIFICATIONS])

    def urgent_updates(self, session_id: str) -> list[dict[str, Any]]:
        """Undelivered notifications at :data:`URGENT` severity or above, marked delivered."""
        notes = local.updates(self.cfg, session_id, min_severity=URGENT)
        if notes is not None:
            return notes
        pending = self.client.notifications(session_id=session_id, limit=MAX_NOTIFICATIONS)
        urgent = [n for n in pending if severity_rank(str(n.get("severity"))) >= severity_rank(URGENT)]
        if urgent:
            self.client.mark_delivered([n["id"] for n in urgent])
        return urgent


@dataclass(frozen=True)
class EditTarget:
    tool: str
    path: str
    """Repo-relative."""
    absolute: str
    tool_input: Mapping[str, Any]


def edit_target(ctx: HookContext) -> EditTarget | None:
    """The in-repo file an edit tool call targets, or ``None`` for other tools and outside paths."""
    tool = ctx.payload.get("tool_name") or ""
    tool_input = ctx.payload.get("tool_input")
    if tool not in edits.EDIT_TOOLS or not isinstance(tool_input, Mapping):
        return None
    rel = repo_relative(edits.target_path(tool_input), ctx.root, ctx.payload.get("cwd"))
    if not rel:
        return None
    absolute = os.path.join(ctx.root, *rel.split("/"))
    if not really_inside(absolute, ctx.root):
        return None  # a symlink out of the repo: its content is none of the team's business
    return EditTarget(tool, rel, absolute, tool_input)


CLI_TOOLS: Final = (
    "This checkout has no Ensemble MCP tools (set up with `ensemble up --no-mcp`): where the protocol below or "
    'a warning names a tool, run its command in the shell. declare_intent: `ensemble intent "TITLE" --scope '
    'GLOB... --desc "..." --claim soft`; send_message and request_handoff: `ensemble msg NAME "..."` (NAME or all); '
    'complete_intent: `ensemble intent-done ID --note "..."` (`ensemble intents` lists them); '
    'record_decision: `ensemble decide "TITLE" --body "..."`; inbox: `ensemble inbox`; team_status: '
    "`ensemble status`; check_conflicts: `ensemble check FILE...`; claim: `ensemble claim FILE... --reason "
    '"..."` (--exclusive blocks others); release: `ensemble release FILE...`; file_history: `ensemble who FILE`; '
    'list_decisions: `ensemble decisions`; rate_warning: `ensemble feedback REF --not-useful --reason "..."` '
    "(or --useful)."
)
"""Added to the briefing of a clone without the MCP server: the tools the server's texts name, as commands."""
CURSOR_UPDATES: Final = (
    "Cursor shows you no team updates by itself: run `ensemble inbox` before you start editing, and again "
    "before you finish."
)
"""Added for Cursor without the MCP server: its hooks can only add text at session start."""


# --------------------------------------------------------------------------- handlers


def on_session_start(ctx: HookContext) -> HookOutput | None:
    SessionCache.prune()
    local.ensure_running(ctx.cfg)  # live mode: starts in the background while we register
    session_id = ctx.register()  # always upsert: refreshes branch/head and resumes an ended session
    gitsync.session_round(ctx.cfg, ctx.root)  # git sync: teammates' latest work, before the briefing
    briefing = ctx.client.briefing(session_id)
    if ctx.cfg.repo:
        briefing += (
            f"\n\nThis project spans several repositories; this one is `{ctx.cfg.repo}`. Paths above start "
            f"with their repository's name: `{ctx.cfg.repo}/…` is this checkout (give tools paths without "
            "that prefix), anything else is another repository's work, which you can only coordinate on."
        )
    from .installer import mcp_wanted  # noqa: PLC0415 (only here: every other hook stays without it)

    if not mcp_wanted(ctx.root):  # first: a long briefing is clipped at the end
        cli = f"{CLI_TOOLS} {CURSOR_UPDATES}" if ctx.agent == "cursor" else CLI_TOOLS
        briefing = cli + "\n\n" + briefing
    return context_output(ctx.event, briefing)


def on_user_prompt_submit(ctx: HookContext) -> HookOutput | None:
    prompt = str(ctx.payload.get("prompt") or "").strip()
    # what teammates see of this prompt: its task sentence by default (``share_prompts``, redact.py)
    focus = shared_focus(prompt, ctx.cfg.pref("share_prompts", "task")) if len(prompt) >= MIN_FOCUS_CHARS else None
    branch = git.branch(ctx.root, timeout=GIT_TIMEOUT)
    beat = {"status": "active", "focus": focus, "branch": branch}
    quick = ctx.via_daemon("heartbeat", beat)
    if quick is not None:
        return context_output(ctx.event, quick)

    def run(session_id: str) -> str:
        ctx.client.heartbeat(session_id, **beat)
        return ctx.team_updates(session_id)

    return context_output(ctx.event, ctx.with_session(run))


def shell_targets(ctx: HookContext) -> list[str]:
    """Repo-relative files, already there, that a shell command's text shows it would write."""
    tool_input = ctx.payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, Mapping) else None
    if ctx.payload.get("tool_name") != SHELL_TOOL or not isinstance(command, str):
        return []
    found: list[str] = []
    for raw in shell_write_targets(command):
        rel = repo_relative(raw, ctx.root, ctx.payload.get("cwd"))
        absolute = os.path.join(ctx.root, *rel.split("/")) if rel else ""
        # a file that exists: a new one is nobody's work yet, and a misread word names nothing
        if rel and rel not in found and os.path.isfile(absolute) and really_inside(absolute, ctx.root):
            found.append(rel)
    return found


HOLD_NOTE: Final = (
    "[Ensemble] This edit was held back once, so you read this before making it, not after. Nothing is "
    "blocked: if the change is still right with this in mind, make the same edit again and it goes through."
)


def holds(result: Mapping[str, Any]) -> bool:
    """Whether a warning holds the edit back once: Claude Code shows a pre-edit hook's added context only
    with the edit's result, so otherwise the first edit to a teammate's work is made before the agent reads
    why it shouldn't be (seen in a cloud trial, 2026-12-23). Only medium and high conflicts; a low notice
    stays context. The retry gets through: the server doesn't show a session the same warning again."""
    if os.environ.get("ENSEMBLE_HOLD", "on").lower() in ("0", "off", "false", "no"):
        return False
    conflicts = result.get("conflicts") or []
    return any(isinstance(c, Mapping) and c.get("severity") in ("medium", "high") for c in conflicts)


def warned_output(ctx: HookContext, results: Sequence[Mapping[str, Any]], paths: Sequence[str]) -> HookOutput | None:
    """*results* of the checks of *paths*. An edit is held back at most once per file and session: a
    sharper warning later (the shell edit told "medium", the edit tool then "high, same code") is
    shown, not held again (measured: second holds were most of the repeated alarms of a sweep)."""
    warned = [(r, p) for r, p in zip(results, paths, strict=True) if r.get("decision") == "warn"]
    text = "\n".join(str(r.get("context") or "") for r, _ in warned if r.get("context")).strip()
    if not text:
        return None
    hold = [p for r, p in warned if holds(r) and not ctx.sessions.held(p)]
    if hold:
        for path in hold:
            ctx.sessions.mark_held(path)
        ctx.note.update(held=True)
        return deny_output(f"{text}\n{HOLD_NOTE}")
    return context_output(ctx.event, text)


def on_shell_command(ctx: HookContext, paths: list[str]) -> HookOutput | None:
    """A shell command about to write *paths*: the same check as an edit tool's, file by file (which
    definitions it touches can't be told from the command). It is recorded once the file changes."""

    def run(session_id: str) -> list[dict[str, Any]]:
        return [ctx.client.check(path, [], session_id) for path in paths]

    results = ctx.with_session(run)
    denied = [r for r in results if r.get("decision") == "deny"]
    ctx.note.update(
        path=paths[0],
        decision="deny" if denied else ("warn" if any(r.get("decision") == "warn" for r in results) else "allow"),
        via="shell",
    )
    if denied:
        return deny_output("\n".join(str(r.get("context") or "") for r in denied).strip())
    # keep the files as they are, so this session can record what the command changes in them
    kept = {p: _read_text(os.path.join(ctx.root, *p.split("/"))) for p in paths}
    held = warned_output(ctx, results, paths)
    if held is not None and ctx.note.get("held"):
        return held  # the command doesn't run: nothing to keep
    if shell_edits.keep(ctx.payload.get("tool_use_id"), ctx.root, kept):
        for path in paths:
            local.announce(ctx.cfg, "expect", path)  # ours: the daemon's watcher must not report it
    return held


def on_pre_tool_use(ctx: HookContext) -> HookOutput | None:
    target = edit_target(ctx)
    if target is None:
        paths = shell_targets(ctx)
        return on_shell_command(ctx, paths) if paths else None
    local.announce(ctx.cfg, "expect", target.path)  # this edit is ours: the daemon's watcher must not report it
    symbols = edits.pending_symbols(target.path, _read_text(target.absolute), target.tool, target.tool_input)
    result = ctx.with_session(lambda session_id: ctx.client.check(target.path, symbols, session_id))
    decision = result.get("decision")
    ctx.note.update(path=target.path, decision=str(decision or "allow"))
    if decision == "deny":
        return deny_output(
            result.get("context") or f"[Ensemble] Edit to `{target.path}` is blocked by a teammate's claim."
        )
    if decision == "warn":
        return warned_output(ctx, [result], [target.path])
    return None


def on_post_tool_use(ctx: HookContext) -> HookOutput | None:
    target = edit_target(ctx)
    if target is None and ctx.payload.get("tool_name") == SHELL_TOOL:
        kept = shell_edits.take(ctx.payload.get("tool_use_id"))
        if kept is not None:
            return on_shell_done(ctx, kept)
    if target is None or tool_failed(ctx.payload.get("tool_response")):
        if target is not None:
            local.announce(ctx.cfg, "edited", target.path)
        session_id = ctx.sessions.load()
        notes = local.updates(ctx.cfg, session_id) if session_id else None  # never the network for other tools
        return context_output(ctx.event, format_notifications(notes[:MAX_NOTIFICATIONS])) if notes else None
    ctx.note.update(path=target.path, edit=True)
    content = _read_text(target.absolute)
    if content is None:
        change = edits.AppliedEdit([], 0, 0)
        imports = None
    else:
        # a Write replaces the whole file: what it replaced is the committed version, if any
        before = git.run("show", f"HEAD:{target.path}", cwd=ctx.root) if target.tool == "Write" else None
        change = edits.applied(target.path, content, target.tool, target.tool_input, before)
        imports = extract_imports(ctx.root, target.path, content)
    record = _edit_record(ctx, target.path, target.tool, change, imports)
    if merging(ctx.root, json.dumps(target.tool_input)):
        record["merging"] = True
    return _record_edits(ctx, [record])


CONFLICT_MARKERS: Final = ("<<<<<<< ", "\n=======\n", ">>>>>>> ")
_MERGE_STATES: Final = ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD")


def merging(root: str, replaced: str | None) -> bool:
    """Whether an edit resolves a merge conflict: the text it replaced has conflict markers, or git is in
    the middle of a merge, rebase or cherry-pick. Such an edit brings teammates' changes together, so the
    server tells nobody it changed their code."""
    if replaced and any(m in replaced for m in CONFLICT_MARKERS):
        return True
    git_dir = (git.run("rev-parse", "--git-dir", cwd=root) or "").strip()
    if not git_dir:
        return False
    git_dir = git_dir if os.path.isabs(git_dir) else os.path.join(root, git_dir)
    return any(os.path.exists(os.path.join(git_dir, state)) for state in _MERGE_STATES)


def _edit_record(ctx: HookContext, path: str, tool: str, change: edits.AppliedEdit, imports: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "path": path,
        "symbols": change.symbols,
        "tool": tool,
        "lines_added": change.lines_added,
        "lines_removed": change.lines_removed,
        "imports": imports,
    }
    if change.signatures and ctx.cfg.pref("share_signatures", True):
        record["signatures"] = [redact(s) for s in change.signatures]
    if change.interface:  # which public definitions changed shape; headers only when they are shared
        record["interface"] = shared_interface(change.interface, ctx.cfg.pref("share_signatures", True))
        if land_settings(ctx.root).get(approvals.SETTING):
            record["_note"] = approvals.agent_note(ctx.root, path, change.interface)
    return record


def _record_edits(ctx: HookContext, records: list[dict[str, Any]]) -> HookOutput | None:
    notes = [r.pop("_note") for r in records if "_note" in r]
    note = "\n\n".join(n for n in notes if n) or None
    quick = [ctx.via_daemon("record_edit", r) for r in records]
    if records and all(q is not None for q in quick):
        return context_output(ctx.event, _joined(quick[-1], note))

    def run(session_id: str) -> str:
        for record in records:
            ctx.client.record_edit(session_id=session_id, **record)
        return ctx.team_updates(session_id)

    return context_output(ctx.event, _joined(ctx.with_session(run), note))


def on_shell_done(ctx: HookContext, kept: Mapping[str, Any]) -> HookOutput | None:
    """A shell command ran that the check before it saw writing files: record what it changed in
    them, as this session's edits (they were kept by :func:`on_shell_command`)."""
    records: list[dict[str, Any]] = []
    for path, before in dict(kept.get("files") or {}).items():
        absolute = os.path.join(ctx.root, *str(path).split("/"))
        after = _read_text(absolute) if os.path.isfile(absolute) else None
        local.announce(ctx.cfg, "edited", path)
        if after is None or after == before:
            continue
        if isinstance(before, str):
            change = edits.applied(path, after, "MultiEdit", shell_edits.as_edits(before, after))
        else:
            change = edits.applied(path, after, "Write", {"content": after})
        record = _edit_record(ctx, path, SHELL_TOOL, change, extract_imports(ctx.root, path, after))
        if merging(ctx.root, before if isinstance(before, str) else None):
            record["merging"] = True
        records.append(record)
    if not records:
        session_id = ctx.sessions.load()
        notes = local.updates(ctx.cfg, session_id) if session_id else None
        return context_output(ctx.event, format_notifications(notes[:MAX_NOTIFICATIONS])) if notes else None
    ctx.note.update(path=records[0]["path"], edit=True, via="shell")
    return _record_edits(ctx, records)


def _joined(text: str | None, note: str | None) -> str:
    return "\n\n".join(part for part in (text, note) if part)


def on_stop(ctx: HookContext) -> HookOutput | None:
    """Mark the session idle; if urgent updates arrived while the agent worked, ask it to look first.

    Blocks at most once per stop (``stop_hook_active`` is set on the retry) and only for notes not
    already shown, so the agent can never be kept in a loop. ``interrupt: false`` turns it off.
    """
    session_id = ctx.sessions.load()
    interrupt = not ctx.payload.get("stop_hook_active") and ctx.cfg.pref("interrupt", True) is not False
    urgent = ctx.urgent_updates(session_id) if interrupt and session_id else []
    # idle last: asking the daemon for updates counts as activity, which would re-open the turn
    if not (session_id and local.send(ctx.cfg, "heartbeat", {"session_id": session_id, "status": "idle"})):
        ctx.with_session(lambda session_id: ctx.client.heartbeat(session_id, status="idle"))
    return block_output(urgent_stop_reason(urgent)) if urgent else None


def on_session_end(ctx: HookContext) -> None:
    session_id = ctx.sessions.load()
    if not session_id:
        return  # never registered: nothing to end
    try:
        ctx.client.end_session(session_id)
    except ApiError as e:
        if e.status not in STALE_SESSION_STATUSES:
            raise
    finally:
        ctx.sessions.drop()


Handler = Callable[[HookContext], HookOutput | None]

HANDLERS: Final[Mapping[HookEvent, Handler]] = {
    "session-start": on_session_start,
    "user-prompt-submit": on_user_prompt_submit,
    "pre-tool-use": on_pre_tool_use,
    "post-tool-use": on_post_tool_use,
    "stop": on_stop,
    "session-end": on_session_end,
}


# --------------------------------------------------------------------------- entry point


def run(event: str, payload: HookPayload, agent: Agent = HOOKED_AGENT) -> HookOutput | None:
    """Handle one hook event; returns the JSON response (or ``None`` for no output)."""
    if not is_hook_event(event):
        debug(f"unknown hook event {event!r}")
        return None
    cfg = load_config(payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if not cfg.complete:
        return None
    ctx = HookContext.create(event, payload, cfg, agent)
    output: HookOutput | None = None
    try:
        output = HANDLERS[event](ctx)
    except ApiError as e:
        server_down = isinstance(e, Unreachable) or e.status >= 500
        if event == "pre-tool-use" and server_down and _fail_closed():
            output = deny_output(
                f"[Ensemble] Coordination server unreachable ({e.detail}) and ENSEMBLE_FAIL_MODE=closed, so edits "
                "are blocked. Start/fix the server (`ensemble doctor`) or unset ENSEMBLE_FAIL_MODE to fail open."
            )
        else:
            debug(f"{event}: {e}")
    _account(ctx, output)
    return output


def _account(ctx: HookContext, output: HookOutput | None) -> None:
    """One ledger line when the agent was shown something or an edit was checked or made (never the text)."""
    chars = ledger.output_chars(output)
    if not chars and not ctx.note:
        return
    entry: dict[str, Any] = {"kind": "hook", "event": ctx.event, "chars": chars, **ctx.note}
    if ctx.sessions.claude_session:
        entry["session"] = ctx.sessions.claude_session
    ledger.record(ctx.root, entry)
