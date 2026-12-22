"""Markdown rendering of Ensemble API payloads for an LLM reader (pure functions, stdlib only).

Every MCP tool answers with text that lands in an agent's context window, so the wording here is
product surface: short, specific (who, what, where, when, with ids for follow-up calls) and ending in
what to do next. Keeping it free of I/O means each message can be unit-tested from a literal payload.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from ...client import ApiError, Unreachable
from ...domain import severity_rank
from ...humanize import ago, code_list, until
from ...untrusted import DECISIONS_HEADING, clip, code, quote

Payload = Mapping[str, Any]
"""A JSON object as returned by the Ensemble HTTP API."""

_DECISION_ORDER: Final[Mapping[str, int]] = {"deny": 0, "warn": 1, "allow": 2}
_CONFLICTS_PER_FILE: Final = 6
_EDITING_SHOWN: Final = 15
WARNING_KINDS: Final = frozenset({"edit_impact", "intent_overlap", "claim_overlap", "merge_risk"})
"""Notifications that warn about someone else's work, shown with a reference to rate them by."""


@dataclass(frozen=True)
class Viewer:
    """Who is reading: lets rows owned by the caller render as "you" instead of their member name."""

    member_id: str
    session_id: str | None
    """The session this MCP process acts for, or ``None`` if it has not been resolved yet."""

    def owns(self, item: Payload) -> bool:
        return bool(item.get("member_id") == self.member_id)

    def who(self, item: Payload, name_key: str = "member_name") -> str:
        name = str(item.get(name_key) or item.get("member") or "?")
        if not self.owns(item):
            return name
        other = item.get("session_id")
        return "you" if not other or other == self.session_id else f"you ({name}, other session)"


# ---------------------------------------------------------------------------------------- errors


def api_error(error: ApiError) -> str:
    """Turn a client error into an instruction the agent can act on (never a stack trace)."""
    detail, status = error.detail, error.status
    if isinstance(error, Unreachable) or status == 0:
        return (
            f"ERROR: Ensemble server unreachable ({detail}). Coordination is temporarily unavailable: "
            "proceed carefully, avoid large cross-cutting changes, and tell the user (`ensemble doctor` diagnoses it)."
        )
    if status == 401:
        return (
            f"ERROR: Ensemble rejected the credentials ({detail}). The user should re-run `ensemble join` "
            "or check ENSEMBLE_TOKEN (`ensemble doctor`)."
        )
    messages = {
        403: f"ERROR: not allowed — {detail}.",
        404: f"Not found: {detail}.",
        409: f"Conflict: {detail}.",
        422: f"ERROR: invalid arguments — {detail}.",
    }
    return messages.get(status, f"ERROR: Ensemble server returned {status}: {detail}")


# ---------------------------------------------------------------------------------------- status


def team_status(status: Payload, viewer: Viewer, *, member_name: str, unread: int, now: float) -> str:
    """The ``team_status`` briefing: agents, intents, claims, hot files, decisions, unread count."""
    project = status["project"]
    policy = project["settings"].get("policy", "guarded")
    lines = [
        f'# Team status — project "{project["name"]}" (policy: {policy})',
        f"You are **{member_name}**; your session: `{viewer.session_id}`.",
    ]
    lines += _sessions_section(status.get("sessions") or [], viewer, now)
    lines += _intents_section(status.get("intents") or [], viewer, now)
    lines += _claims_section(status.get("claims") or [], viewer, now)

    hot = status.get("hot_files") or []
    if hot:
        lines.append("\n## Hot files (last 24h)")
        lines += [
            f"- `{h['path']}` — {h['edits']} edits by {', '.join(h.get('members') or [])} "
            f"(last {ago(h.get('last_at'), now)})"
            for h in hot[:10]
        ]

    decisions = status.get("decisions") or []
    if decisions:
        lines.append("\n" + DECISIONS_HEADING)
        for d in decisions[:12]:
            body = f" — {quote(d['body'], 160)}" if d.get("body") else ""
            lines.append(f"- `{d['id']}` {quote(d['title'], 200)}{body}")

    if unread:
        lines.append(f"\nYou have **{unread} unread notification(s)** — call `inbox`.")
    return "\n".join(lines)


def _sessions_section(sessions: Sequence[Payload], viewer: Viewer, now: float) -> list[str]:
    lines = [f"\n## Active agents ({len(sessions)})"]
    if not sessions:
        lines.append("- Nobody is active.")
    for s in sessions[:20]:
        who = "you (this session)" if s["id"] == viewer.session_id else viewer.who(s)
        branch = code(s["branch"], 80) if s.get("branch") else None
        facts = (s.get("agent"), branch, s.get("status"), ago(s.get("last_seen"), now))
        focus = f" — {quote(s['focus'], 160)}" if s.get("focus") else ""
        lines.append(f"- **{who}** [{', '.join(x for x in facts if x)}]{focus}")
    return lines


def _intents_section(intents: Sequence[Payload], viewer: Viewer, now: float) -> list[str]:
    lines = [f"\n## Intents ({len(intents)})"]
    if not intents:
        lines.append("- None declared.")
    for i in intents[:20]:
        scope = f" — files: {code_list(i.get('scope'))}" if i.get("scope") else ""
        syms = f"; symbols: {code_list(i.get('symbols'), 4)}" if i.get("symbols") else ""
        lines.append(
            f"- `{i['id']}` [{i['status']}] **{viewer.who(i)}**: {quote(i['title'], 200)}{scope}{syms} "
            f"({ago(i.get('updated_at'), now)})"
        )
    return lines


def _claims_section(claims: Sequence[Payload], viewer: Viewer, now: float) -> list[str]:
    manual = [c for c in claims if c.get("source") != "auto"]
    auto = [c for c in claims if c.get("source") == "auto"]
    lines = [f"\n## Claims ({len(manual)})"]
    if not manual:
        lines.append("- None.")
    for c in manual[:25]:
        sym = f" :: `{c['symbol']}`" if c.get("symbol") else ""
        why = f" — {quote(c['reason'], 100)}" if c.get("reason") else ""
        mode = c["mode"].upper() if c["mode"] == "exclusive" else c["mode"]
        lines.append(
            f"- `{c['pattern']}`{sym} — {viewer.who(c)} "
            f"({mode}, expires {until(c.get('expires_at'), now)}; id `{c['id']}`){why}"
        )
    if auto:
        editing = sorted({f"`{c['pattern']}` ({viewer.who(c)})" for c in auto})
        more = " …" if len(editing) > _EDITING_SHOWN else ""
        lines.append(f"- Being edited right now: {', '.join(editing[:_EDITING_SHOWN])}{more}")
    return lines


# ---------------------------------------------------------------------------------------- intents


def overlap_lines(overlaps: Sequence[Payload]) -> list[str]:
    """One bullet per overlap, strongest first as the server sends them, with the id to follow up on."""
    out = []
    for o in overlaps[:12]:
        ref = o.get("intent_id") or o.get("claim_id")
        ref_s = f" (`{ref}`)" if ref else ""
        out.append(f"- [{o['severity']}] {o['message']}{ref_s}")
    return out


def overlap_advice(overlaps: Sequence[Payload], intent_id: str) -> str:
    """What to do next, driven by the most severe overlap."""
    if not overlaps:
        return f'Advice: no overlaps — proceed. Call `complete_intent("{intent_id}", summary)` when done.'
    top = max(overlaps, key=lambda o: severity_rank(o["severity"]))
    who = top.get("member") or "the other member"
    if top["severity"] == "block":
        return (
            f"Advice: {who} holds an EXCLUSIVE claim inside your scope. Do not edit those files: "
            f'`request_handoff(path)`, `send_message("{who}", ...)`, narrow your files, or ask the user.'
        )
    if top["severity"] == "high":
        return (
            f"Advice: you and {who} target the same code. Coordinate before editing "
            f'(`send_message("{who}", ...)`), agree who changes what, or split the work.'
        )
    return (
        f"Advice: overlap is at file/topic level ({who}). Proceed, keep shared interfaces stable, re-read files "
        f"before editing, and tell {who} via `send_message` if you change anything they depend on. "
        "They have been notified of your intent."
    )


def intent_claimed(claims: Sequence[Payload], mode: str) -> str:
    ids = ", ".join(f"`{c['id']}`" for c in claims)
    return f"Claimed ({mode}) for the life of this intent: {ids}"


def intent_claim_refused(detail: str) -> str:
    return (
        f"Exclusive claim REFUSED — {detail}. The intent is declared without claims; "
        "retry `claim` with exclusive=false, narrow the files, or `request_handoff`."
    )


def intent_declared(
    intent: Payload, overlaps: Sequence[Payload], *, claim_note: str | None, claim_conflicts: Sequence[Payload]
) -> str:
    """Result of ``declare_intent``: the id, the claim outcome, and every overlap with advice.

    *claim_conflicts* already reported as an intent overlap (same claim id) are not repeated.
    """
    lines = [f"Intent declared: `{intent['id']}` — {quote(intent['title'], 200)}"]
    if intent.get("scope"):
        lines.append(f"Files: {code_list(intent['scope'], 10)}")
    if claim_note:
        lines.append(claim_note)
    seen = {o.get("claim_id") for o in overlaps if o.get("claim_id")}
    extra = [c for c in claim_conflicts if c.get("claim_id") not in seen]
    if extra:
        lines.append("\n## Claim overlaps")
        lines += [f"- [{c['severity']}] {c['message']}" for c in extra[:10]]
    lines.append(f"\n## Overlaps with others' work ({len(overlaps)})")
    lines += overlap_lines(overlaps) or ["- None."]
    lines.append("\n" + overlap_advice(overlaps, intent["id"]))
    return "\n".join(lines)


def intent_updated(intent: Payload, overlaps: Sequence[Payload], *, files_changed: bool) -> str:
    lines = [f"Intent `{intent['id']}` updated — {quote(intent['title'], 200)} [{intent['status']}]"]
    if intent.get("scope"):
        lines.append(f"Files: {code_list(intent['scope'], 10)}")
    if files_changed:
        lines.append("Note: claims are unchanged; use `claim` / `release` to match the new files.")
    if overlaps:
        lines.append(f"\n## Overlaps ({len(overlaps)})")
        lines += overlap_lines(overlaps)
        lines.append("\n" + overlap_advice(overlaps, intent["id"]))
    return "\n".join(lines)


def intent_completed(intent: Payload, released: Sequence[str]) -> str:
    on = f" on {code_list(list(released))}" if released else ""
    return (
        f"Intent `{intent['id']}` {quote(intent['title'], 200)} marked done. Released {len(released)} claim(s){on}. "
        "Your summary was shared with the team."
    )


# ---------------------------------------------------------------------------------------- claims & checks


def check_results(results: Iterable[Payload]) -> str:
    """Per-file allow / warn / deny from ``/check``, denials first, with the reasons and next step."""
    items = sorted(results, key=lambda r: (_DECISION_ORDER.get(r["decision"], 3), r["path"]))
    counts = {k: sum(1 for r in items if r["decision"] == k) for k in _DECISION_ORDER}
    lines = [
        f"## Conflict check — {len(items)} file(s): "
        f"{counts['deny']} deny, {counts['warn']} warn, {counts['allow']} allow"
    ]
    clear = [r["path"] for r in items if r["decision"] == "allow"]
    for r in items:
        if r["decision"] == "allow":
            continue
        conflicts = r.get("conflicts") or []
        lines.append(f"\n**{r['decision'].upper()}** `{r['path']}`")
        for c in conflicts[:_CONFLICTS_PER_FILE]:
            ref = c.get("claim_id") or c.get("intent_id")
            lines.append(f"- ({c['severity']}) {c['message']}" + (f" [`{ref}`]" if ref else ""))
        if len(conflicts) > _CONFLICTS_PER_FILE:
            lines.append(f"- …and {len(conflicts) - _CONFLICTS_PER_FILE} more.")
    if clear:
        lines.append(f"\nClear: {code_list(clear, 20)}")
    if counts["deny"]:
        lines.append(
            "\nDenied files are blocked by an exclusive claim: do not edit them or work around it. "
            "Use `request_handoff(path)`, `send_message`, or ask the user."
        )
    elif counts["warn"]:
        lines.append("\nWarnings are informational: re-read those files before editing and keep others' changes.")
    return "\n".join(lines)


def claims_taken(claims: Sequence[Payload], conflicts: Sequence[Payload], *, mode: str, now: float) -> str:
    lines = [f"Claimed ({mode}):"]
    for c in claims:
        sym = f" :: `{c['symbol']}`" if c.get("symbol") else ""
        lines.append(f"- `{c['pattern']}`{sym} — id `{c['id']}`, expires {until(c.get('expires_at'), now)}")
    if conflicts:
        lines.append("\nOverlapping claims (holders were notified):")
        lines += [f"- [{c['severity']}] {c['message']}" for c in conflicts[:10]]
    lines.append("\nRelease with `release` when done (claims also expire).")
    return "\n".join(lines)


def claim_refused(detail: str) -> str:
    return (
        f"Exclusive claim REFUSED — {detail}.\nOptions: claim soft instead, "
        "`request_handoff(path)` to ask the holder, or work on something else."
    )


def nothing_released(own_claims: Sequence[Payload]) -> str:
    """Explain a release that matched nothing, listing what the caller actually holds."""
    if own_claims:
        hint = "Your active claims: " + ", ".join(f"`{c['pattern']}` (`{c['id']}`)" for c in own_claims[:15])
    else:
        hint = "You hold no manual/intent claims."
    return f"Released 0 claims (patterns must equal the claimed pattern exactly). {hint}"


def handoff_requested(path: str, notified: Sequence[str]) -> str:
    who = ", ".join(notified) or "the holder"
    return (
        f"Handoff requested from {who} for `{path}`. They were notified. Work on something else meanwhile; "
        f'check `inbox` or `check_conflicts(["{path}"])` later.'
    )


# ---------------------------------------------------------------------------------------- inbox & decisions


def inbox(notes: Sequence[Payload], now: float) -> str:
    if not notes:
        return "Inbox empty — no unread notifications."
    lines = [f"## Inbox — {len(notes)} unread"]
    for n in notes:
        ref = n.get("ref") or {}
        refs = ", ".join(f"{k}: `{ref[k]}`" for k in ("intent_id", "claim_id", "path", "decision_id") if ref.get(k))
        rate = f" · n{n['id']}" if n.get("kind") in WARNING_KINDS and isinstance(n.get("id"), int) else ""
        lines.append(
            f"- [{n['severity']}] {n['kind']}{rate} · {ago(n.get('created_at'), now)} — {n['title']}"
            + (f" ({refs})" if refs else "")
        )
        if n.get("body"):
            lines.append(f"  {clip(n['body'], 600)}")  # quoted by the server already
    kinds = {n["kind"] for n in notes}
    if "handoff_request" in kinds:
        lines.append(
            "\nHandoff requested: if you are done with the file, `release` it; otherwise reply with `send_message`."
        )
    elif "message" in kinds:
        lines.append("\nReply with `send_message(to, body)` if needed.")
    if kinds & WARNING_KINDS:
        lines.append("A warning (n…) that turns out wrong or not useful: say so with `rate_warning`.")
    return "\n".join(lines)


def decision_recorded(decision: Payload) -> str:
    tags = f" [{', '.join(decision['tags'])}]" if decision.get("tags") else ""
    return (
        f"Decision recorded: `{decision['id']}` — {quote(decision['title'], 200)}{tags}. "
        "Shared with the whole team and future sessions."
    )


def decisions(rows: Sequence[Payload], query: str, now: float) -> str:
    matching = f" matching {query!r}" if query.strip() else ""
    if not rows:
        return f"No team decisions{matching}."
    lines = [f"## Team decisions ({len(rows)}){matching}"]
    for d in rows[:30]:
        tags = f" [{', '.join(d['tags'])}]" if d.get("tags") else ""
        who = f"{d.get('member_name', '?')}, {ago(d.get('created_at'), now)}"
        lines.append(f"- `{d['id']}` {quote(d['title'], 200)}{tags} — {who}")
        if d.get("body"):
            lines.append(f"  {quote(d['body'], 400)}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------- files


def file_history(history: Payload, viewer: Viewer, now: float) -> str:
    """Claims, covering intents, recent edits and import graph of one file."""
    lines = [f"## `{history['path']}`"]
    claims = history.get("claims") or []
    lines.append(f"\n### Claims ({len(claims)})")
    for c in claims[:10]:
        sym = f" :: `{c['symbol']}`" if c.get("symbol") else ""
        why = f" — {quote(c['reason'], 100)}" if c.get("reason") else ""
        lines.append(
            f"- {viewer.who(c)}: {c['mode']} ({c.get('source')}) on `{c['pattern']}`{sym}, expires "
            f"{until(c.get('expires_at'), now)} (`{c['id']}`){why}"
        )
    if not claims:
        lines.append("- None.")

    intents = history.get("intents") or []
    if intents:
        lines.append(f"\n### Intents covering it ({len(intents)})")
        lines += [f"- `{i['id']}` [{i['status']}] {viewer.who(i)}: {quote(i['title'], 200)}" for i in intents[:10]]

    edits = history.get("recent_edits") or []
    lines.append(f"\n### Recent edits ({len(edits)})")
    for e in edits[:12]:
        syms = f" {code_list(e.get('symbols'), 4)}" if e.get("symbols") else ""
        lines.append(
            f"- {viewer.who(e)} {ago(e.get('created_at'), now)}{syms} "
            f"(+{e.get('lines_added', 0)}/-{e.get('lines_removed', 0)})"
        )
    if not edits:
        lines.append("- None recorded.")

    if history.get("dependents"):
        lines.append(f"\n### Imported by\n{code_list(history['dependents'], 15)}")
    if history.get("imports"):
        lines.append(f"\n### Imports\n{code_list(history['imports'], 15)}")
    return "\n".join(lines)
