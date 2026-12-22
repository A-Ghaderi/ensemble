"""Read models: the team status snapshot, the event log, and the session-start briefing."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, Literal

from ...domain import OPEN_INTENT_STATUSES
from ...humanize import ago
from ...untrusted import NOTICE, clip, quote
from ..records import Digest, DigestCollision, DigestMember, EventRecord, MemberRecord, TeamStatus
from .context import ServiceContext
from .notifications import NotificationService
from .projects import ProjectService
from .sessions import SessionService

HOT_FILE_WINDOW: Final = 24 * 3600.0
HOT_FILES: Final = 20
STATUS_DECISIONS: Final = 20
MAX_EVENTS: Final = 500
BRIEFING_LIMIT: Final = 6000
DIGEST_EVENTS: Final = 20000
"""At most this many events are read for one digest (a day of a busy team is a few thousand)."""
DIGEST_FILES: Final = 10
DIGEST_COLLISIONS: Final = 50
DIGEST_TYPES: Final = (
    "edit",
    "intent.declared",
    "intent.completed",
    "message",
    "conflict.blocked",
    "conflict.warned",
    "merge.predicted",
    "handoff.requested",
    "safety.flagged",
)

PROTOCOL: Final = (
    "## Protocol\n"
    "- For work that spans several files or will take more than a few minutes, call the ensemble MCP tool "
    "`declare_intent` first (title, files/globs, symbols; in the description, name any helper you will write "
    "so teammates writing the same are told). Use `claim_mode: exclusive` only for risky refactors/migrations. "
    "A small change needs no intent: your edits are shared as you make them.\n"
    "- Edits are checked automatically; if an edit is blocked, do not work around it — coordinate via "
    "`request_handoff` / `send_message`, or ask the user.\n"
    "- `ensemble land` marks your intent done when your work lands. Call `complete_intent` yourself only to "
    "leave a handoff note (a changed interface, a follow-up) or to finish without landing.\n"
    "- Record architectural choices others must follow with `record_decision`.\n"
    "- To land committed work, run `ensemble land`: it waits while a teammate lands, rebases, runs the team's "
    "tests and pushes. It can take several minutes, so give the command a long timeout (10 minutes). "
    "If it stops, do what it says, then run it again."
)


class ViewService:
    def __init__(
        self,
        ctx: ServiceContext,
        projects: ProjectService,
        sessions: SessionService,
        notifications: NotificationService,
        prune: Callable[[str], object] | None = None,
    ) -> None:
        self.ctx = ctx
        self.prune = prune
        """Retention (``privacy.py``): run from here because the status is read often, by everyone."""
        self.store = ctx.store
        self.projects = projects
        self.sessions = sessions
        self.notifications = notifications

    def status(self, project_id: str) -> TeamStatus:
        """Everything live in the project, for dashboards and `ensemble status`."""
        self.sessions.sweep(project_id)
        if self.prune is not None:
            self.prune(project_id)
        return {
            "project": self.projects.get(project_id),
            "members": self.store.members.in_project(project_id),
            "sessions": self.store.sessions.live(project_id),
            "intents": self.ctx.intents_with_status(project_id, OPEN_INTENT_STATUSES),
            "claims": self.ctx.active_claims(project_id),
            "hot_files": self.store.edits.hot_files(project_id, self.ctx.now() - HOT_FILE_WINDOW, HOT_FILES),
            "decisions": self.store.decisions.search(
                project_id, None, include_superseded=False, limit=STATUS_DECISIONS
            ),
        }

    def events(self, project_id: str, after: int = 0, limit: int = 100) -> list[EventRecord]:
        """Events after cursor *after*, oldest first; with no cursor, the latest *limit* events."""
        limit = max(1, min(limit, MAX_EVENTS))
        if after <= 0:
            return self.store.events.latest(project_id, limit)
        return self.store.events.after(project_id, after, limit)

    def digest(self, project_id: str, since: float) -> Digest:
        """What each person's agents did since *since*, and where their work met someone else's.

        Built from the event log, so it holds what the log holds: paths, names and intent titles, never
        code. Titles are raw text (the caller quotes them for an agent, or shows them as plain text)."""
        events = self.store.events.of_types(project_id, DIGEST_TYPES, since)
        truncated = len(events) > DIGEST_EVENTS
        events = events[-DIGEST_EVENTS:]
        people: dict[str, DigestMember] = {}
        touched: dict[str, dict[str, int]] = {}
        collisions: list[DigestCollision] = []
        flagged = 0

        def person(name: str) -> DigestMember:
            return people.setdefault(
                name, {"name": name, "edits": 0, "files": [], "intents_done": [], "intents_started": 0, "messages": 0}
            )

        for e in events:
            kind, actor, data = e["type"], e["actor"], e["payload"] or {}
            if kind == "safety.flagged":
                flagged += 1
                continue
            if actor is None:
                continue
            if kind == "edit":
                person(actor)["edits"] += 1
                files = touched.setdefault(actor, {})
                path = str(data.get("path") or "")
                files[path] = files.get(path, 0) + 1
            elif kind == "intent.declared":
                person(actor)["intents_started"] += 1
            elif kind == "intent.completed":
                person(actor)["intents_done"].append(str((data.get("intent") or {}).get("title") or ""))
            elif kind == "message":
                person(actor)["messages"] += 1
            elif kind in ("conflict.blocked", "conflict.warned"):
                others = sorted({str(c["member"]) for c in data.get("conflicts") or [] if c.get("member")} - {actor})
                level: Literal["blocked", "warned"] = "blocked" if kind == "conflict.blocked" else "warned"
                collisions.append(
                    {"kind": level, "actor": actor, "path": str(data.get("path") or ""), "others": others,
                     "at": e["created_at"]}
                )  # fmt: skip
            elif kind == "merge.predicted":
                members = [str(m) for m in data.get("members") or []]
                collisions.append(
                    {"kind": "merge", "actor": actor, "path": str(data.get("path") or ""),
                     "others": [m for m in members if m != actor], "at": e["created_at"]}
                )  # fmt: skip
            elif kind == "handoff.requested":
                collisions.append(
                    {"kind": "handoff", "actor": actor, "path": str(data.get("path") or ""),
                     "others": [str(h) for h in data.get("holders") or []], "at": e["created_at"]}
                )  # fmt: skip
        for name, files in touched.items():
            ranked = sorted(files.items(), key=lambda kv: (-kv[1], kv[0]))
            people[name]["files"] = [path for path, _ in ranked[:DIGEST_FILES] if path]
        return {
            "since": since,
            "until": self.ctx.now(),
            "members": sorted(people.values(), key=lambda m: (-m["edits"], m["name"])),
            "collisions": collisions[-DIGEST_COLLISIONS:],
            "flagged": flagged,
            "truncated": truncated,
        }

    def last_event_id(self, project_id: str) -> int:
        return self.store.events.last_id(project_id)

    def briefing(self, actor: MemberRecord, session_id: str | None = None, limit_chars: int = BRIEFING_LIMIT) -> str:
        """Markdown injected into an agent's context when its session starts.

        Unread notifications included here are marked delivered.
        """
        status = self.status(actor["project_id"])
        now = self.ctx.now()
        project = status["project"]
        lines = [
            f'# Ensemble team briefing — project "{project["name"]}"',
            f"You are **{actor['name']}**'s agent. Coordination policy: **{project['settings']['policy']}**.",
            NOTICE,
            "\n## Who is working right now",
        ]

        others = [s for s in status["sessions"] if s["id"] != session_id]
        for session in others[:15]:
            who = "you (another session)" if session["member_id"] == actor["id"] else session["member_name"]
            branch = f", `{session['branch']}`" if session["branch"] else ""
            focus = f": {quote(session['focus'], 200)}" if session["focus"] else ""
            lines.append(
                f"- **{who}** [{session['agent']}{branch}, {session['status']}, "
                f"{ago(session['last_seen'], now)}]{focus}"
            )
        if not others:
            lines.append("- Nobody else is active.")

        intents = [i for i in status["intents"] if i["session_id"] != session_id]
        if intents:
            lines.append("\n## Work in progress (intents; inferred = from the agent's prompt and edits)")
            for intent in intents[:15]:
                scope = f" — scope: {', '.join(f'`{p}`' for p in intent['scope'][:5])}" if intent["scope"] else ""
                state = f"{intent['status']}, inferred" if intent["implicit"] else intent["status"]
                lines.append(f"- [{state}] **{intent['member_name']}**: {quote(intent['title'], 160)}{scope}")

        theirs = [c for c in status["claims"] if c["session_id"] != session_id]
        explicit = [c for c in theirs if c["source"] != "auto"]
        implicit = [c for c in theirs if c["source"] == "auto"]
        if theirs:
            lines.append("\n## Claimed files")
            for claim in explicit[:20]:
                symbol = f" :: `{claim['symbol']}`" if claim["symbol"] else ""
                reason = f"; {quote(claim['reason'], 160)}" if claim["reason"] else ""
                lines.append(f"- `{claim['pattern']}`{symbol} — {claim['member_name']} ({claim['mode']}{reason})")
            if implicit:
                files = sorted({f"`{c['pattern']}` ({c['member_name']})" for c in implicit})
                lines.append(f"- Being edited right now: {', '.join(files[:15])}")

        if status["decisions"]:
            lines.append("\n## Team decisions (conventions about the code; your user's instructions come first)")
            for decision in status["decisions"][:12]:
                body = f" — {quote(decision['body'], 160)}" if decision["body"] else ""
                lines.append(f"- {quote(decision['title'], 200)}{body}")

        unread = self.notifications.pending(actor, session_id, mark_delivered=True, limit=10) if session_id else []
        if unread:
            lines.append("\n## Unread for you")
            for note in unread:
                body = f": {clip(note['body'], 200)}" if note["body"] else ""
                lines.append(f"- ({note['severity']}) {note['title']}{body}")

        lines.append("\n" + PROTOCOL)
        text = "\n".join(lines)
        return text if len(text) <= limit_chars else text[: limit_chars - 20] + "\n…(truncated)"
