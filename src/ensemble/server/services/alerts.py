"""Team alerts in Slack or Discord: the important notifications (high severity by default), once each.

A notification goes to one member's agent; the same news often goes to several (both sides of an
overlap). A channel gets it once per subject within the project's dedupe window. Direct messages
never go to a channel. Teammates' text is escaped so it can't ping a channel (``@here``) or hide a link.
Webhook URLs are secrets: only admins see them, and only masked.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, Final, get_args

from ...domain import SEVERITIES, Severity, severity_rank
from ...humanize import truncate
from ..errors import InvalidInput, NotFound, PermissionDenied
from ..records import AlertChannel as Channel
from ..records import AlertConfig, JSONObject, MemberRecord
from .context import ServiceContext

log = logging.getLogger("ensemble.alerts")

CHANNELS: Final[tuple[Channel, ...]] = get_args(Channel)
PRIVATE_KINDS: Final = frozenset({"message"})
"""Never posted to a channel: they were written to one person."""
_HOSTS: Final[Mapping[Channel, tuple[str, ...]]] = {
    "slack": ("hooks.slack.com",),
    "discord": ("discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"),
}
_PATHS: Final[Mapping[Channel, str]] = {"slack": "/services/", "discord": "/api/webhooks/"}
TIMEOUT: Final = 10.0

Poster = Callable[[str, JSONObject], None]


def valid_url(channel: Channel, url: str) -> bool:
    """Only the channel's own webhook endpoint: the server must not be talked into calling anything else."""
    parts = urllib.parse.urlsplit(url.strip())
    return parts.scheme == "https" and parts.hostname in _HOSTS[channel] and parts.path.startswith(_PATHS[channel])


def mask(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    tail = parts.path.rstrip("/").rsplit("/", 1)[-1]
    prefix = next((p for p in _PATHS.values() if parts.path.startswith(p)), "/")
    return f"{parts.scheme}://{parts.hostname}{prefix}…{tail[-4:]}"


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _plain(text: str) -> str:
    """Discord: no mentions (also blocked by ``allowed_mentions``) and no masked links."""
    text = re.sub(r"@(everyone|here)", "@\u200b\\1", text)
    return text.replace("](", "]\u200b(")


def payload(channel: Channel, project: str, severity: Severity, title: str, body: str, member: str) -> JSONObject:
    icon = {"block": "⛔", "high": "🔴", "medium": "🟠", "low": "🔵"}.get(severity, "ℹ️")
    first = truncate(" ".join(body.split()), 300)
    if channel == "slack":
        text = f"{icon} *{_slack_escape(project)}* · {_slack_escape(title)} _(to {_slack_escape(member)})_"
        return {"text": text + (f"\n>{_slack_escape(first)}" if first else "")}
    text = f"{icon} **{_plain(project)}** · {_plain(title)} *(to {_plain(member)})*"
    return {"content": text + (f"\n> {_plain(first)}" if first else ""), "allowed_mentions": {"parse": []}}


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """The allowlist checks the URL an admin gave; a redirect would send the alert somewhere it didn't check."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


_OPENER: Final = urllib.request.build_opener(_NoRedirects)


def post_json(url: str, body: JSONObject) -> None:
    request = urllib.request.Request(  # noqa: S310 (valid_url: https to Slack/Discord only)
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with _OPENER.open(request, timeout=TIMEOUT):
            pass
    except (urllib.error.URLError, OSError) as error:
        log.warning("alert webhook failed: %s", error)


class AlertService:
    def __init__(self, ctx: ServiceContext, post: Poster = post_json) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.post = post
        self._sent: dict[tuple[str, str, str], float] = {}  # (project, channel, subject) -> when

    # ------------------------------------------------------------------ configuration (admins)

    def _admin(self, actor: MemberRecord) -> None:
        if actor["role"] != "admin":
            raise PermissionDenied("admin role required")

    def configure(self, actor: MemberRecord, channel: str, url: str, min_severity: str = "high") -> AlertConfig:
        self._admin(actor)
        kind = _channel(channel)
        if not valid_url(kind, url):
            host = _HOSTS[kind][0]
            raise InvalidInput(f"a {kind} webhook URL starts with https://{host}{_PATHS[kind]}")
        if min_severity not in SEVERITIES:
            raise InvalidInput(f"min_severity must be one of {', '.join(SEVERITIES)}")
        self.store.webhooks.upsert(actor["project_id"], kind, url.strip(), min_severity, self.ctx.now())
        self.ctx.emit(actor["project_id"], "project.settings", actor["name"], {"alerts": kind})
        return self._public(self.store.webhooks.get(actor["project_id"], kind))

    def remove(self, actor: MemberRecord, channel: str) -> bool:
        self._admin(actor)
        removed = self.store.webhooks.delete(actor["project_id"], _channel(channel)) > 0
        if removed:
            self.ctx.emit(actor["project_id"], "project.settings", actor["name"], {"alerts": f"{channel} removed"})
        return removed

    def list(self, actor: MemberRecord) -> list[AlertConfig]:
        self._admin(actor)
        return [self._public(row) for row in self.store.webhooks.in_project(actor["project_id"])]

    def test(self, actor: MemberRecord, channel: str) -> None:
        self._admin(actor)
        row = self.store.webhooks.get(actor["project_id"], _channel(channel))
        if row is None:
            raise NotFound(f"no {channel} alerts configured")
        project = self.store.projects.get(actor["project_id"])
        name = project["name"] if project else actor["project_id"]
        body = payload(row["channel"], name, "info", "Ensemble alerts work", f"Set up by {actor['name']}.", "the team")
        self.ctx.background(lambda: self.post(row["url"], body))

    @staticmethod
    def _public(row: Mapping[str, Any] | None) -> AlertConfig:
        if row is None:
            raise NotFound("alert channel not found")
        return {
            "channel": row["channel"],
            "url": mask(row["url"]),
            "min_severity": row["min_severity"],
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------ delivery

    def consider(
        self, project_id: str, member_id: str, kind: str, severity: Severity, title: str, body: str, ref: JSONObject
    ) -> None:
        """Called for every new notification: post it where the project asked for it."""
        if kind in PRIVATE_KINDS:
            return
        hooks = [
            h
            for h in self.store.webhooks.in_project(project_id)
            if severity_rank(severity) >= severity_rank(h["min_severity"])
        ]
        if not hooks:
            return
        now = self.ctx.now()
        window = self.ctx.settings(project_id).dedupe_window
        subject = f"{kind}:{_subject(ref) or title}"
        project = self.store.projects.get(project_id)
        member = self.store.members.get(member_id)
        for hook in hooks:
            key = (project_id, hook["channel"], subject)
            if now - self._sent.get(key, float("-inf")) < max(window, 60.0):
                continue
            self._sent[key] = now
            message = payload(
                hook["channel"],
                project["name"] if project else project_id,
                severity,
                title,
                body,
                member["name"] if member else "someone",
            )
            self.ctx.background(self._sender(str(hook["url"]), message))
        if len(self._sent) > 10_000:
            self._sent = {k: t for k, t in self._sent.items() if now - t < window}

    def _sender(self, url: str, message: JSONObject) -> Callable[[], None]:
        return lambda: self.post(url, message)


def _channel(value: str) -> Channel:
    for channel in CHANNELS:
        if value == channel:
            return channel
    raise InvalidInput(f"channel must be one of {', '.join(CHANNELS)}")


def _subject(ref: Mapping[str, Any]) -> str:
    """What a notification is about, the same for everyone told about it."""
    ids = [str(ref[k]) for k in ("intent_id", "claim_id", "path", "pull") if ref.get(k)]
    overlaps = ref.get("overlaps")
    if isinstance(overlaps, list):  # both sides of an overlap: the same pair, either way round
        ids = sorted({*ids, *(str(o) for o in overlaps if o)})
    return ",".join(ids)
