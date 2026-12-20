"""Server-Sent Events, pushed as soon as a change commits.

* ``/stream``: the project's event log (the dashboard's live feed). Every member sees it.
* ``/inbox/stream``: the caller's own notifications as they are created, plus ``read`` frames when
  some of them get delivered or acknowledged elsewhere. Local agents (``ensemble daemon``) keep this
  open so hooks can answer "anything new for me?" without a network round trip.

Both wait on the :class:`~.feed.ChangeFeed`, with a slow fallback poll in case a write happened in
another process (e.g. a second server instance on the same database file).
"""

from __future__ import annotations

import asyncio
import json
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Final, NamedTuple

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..errors import Unauthorized
from ..records import MemberRecord
from ..tokens import hash_secret
from .deps import AuthorizationHeader, EnsembleDep, MemberDep, bearer_token
from .feed import ChangeFeed

FALLBACK_POLL_SECONDS: Final = 5.0
KEEPALIVE_SECONDS: Final = 15.0
BATCH: Final = 200
RETRY_MS: Final = 3000
TICKET_SECONDS: Final = 60.0

router = APIRouter()

Frame = str
Read = Callable[[], Sequence[Frame]]
"""Returns the frames that are new since the previous call (runs in a worker thread)."""


def frame(event: str, data: object, event_id: int | None = None) -> Frame:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


class _Ticket(NamedTuple):
    project_id: str
    token_hash: str
    expires: float


class StreamTickets:
    """Short-lived, single-use stand-ins for a member token in stream URLs.

    ``EventSource`` can't send an ``Authorization`` header, so the browser has to put a credential
    in the URL, and URLs end up in proxy and access logs. A ticket that works once, within a
    minute, is worthless in a log. A ticket remembers the token it was issued for (by hash), so the
    stream it opens closes when that token is rotated or revoked.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._tickets: dict[str, _Ticket] = {}

    def issue(self, project_id: str, token_hash: str) -> str:
        ticket = "stk_" + secrets.token_urlsafe(24)
        now = self._clock()
        with self._lock:
            self._tickets = {k: t for k, t in self._tickets.items() if t.expires > now}
            self._tickets[ticket] = _Ticket(project_id, token_hash, now + TICKET_SECONDS)
        return ticket

    def redeem(self, project_id: str, ticket: str) -> str:
        """The token hash the ticket stands for; raises :class:`Unauthorized` if unknown, used or expired."""
        with self._lock:
            entry = self._tickets.pop(ticket, None)
        if entry is None or entry.project_id != project_id or entry.expires <= self._clock():
            raise Unauthorized("invalid or expired stream ticket")
        return entry.token_hash


Allowed = Callable[[], bool]
"""Whether the credential a stream was opened with is still good (runs in a worker thread)."""


async def _push(feed: ChangeFeed, request: Request, read: Read, allowed: Allowed) -> AsyncIterator[Frame]:
    yield f"retry: {RETRY_MS}\n\n"
    loop = asyncio.get_running_loop()
    quiet_since = loop.time()
    async with feed.subscribe() as changes:
        while not await request.is_disconnected():
            changes.clear()  # before reading: a commit during the read makes the next wait return at once
            if not await asyncio.to_thread(allowed):  # revoked or rotated since the stream opened
                yield frame("revoked", {"detail": "this token is no longer valid"})
                return
            frames = await asyncio.to_thread(read)
            for item in frames:
                yield item
            if frames:
                quiet_since = loop.time()
            elif loop.time() - quiet_since >= KEEPALIVE_SECONDS:
                quiet_since = loop.time()
                yield ": keep-alive\n\n"
            await changes.wait(FALLBACK_POLL_SECONDS)


def _response(frames: AsyncIterator[Frame]) -> StreamingResponse:
    return StreamingResponse(
        frames, media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


def _cursor(request: Request, after: int) -> int:
    last_event_id = request.headers.get("last-event-id", "")
    return int(last_event_id) if last_event_id.isdigit() else after


def _member(
    request: Request, ensemble: EnsembleDep, pid: str, authorization: str | None, token: str, ticket: str
) -> tuple[MemberRecord, Allowed]:
    """Who is streaming, and how to tell later whether their credential still holds.

    Clients that can send headers (the daemon) use ``Authorization``; browsers use ``?ticket=``
    (see :class:`StreamTickets`). ``?token=`` still works for older dashboards and scripts.
    """
    if ticket and not bearer_token(authorization):
        token_hash = _tickets(request).redeem(pid, ticket)
        member = ensemble.projects.member_by_token_hash(pid, token_hash)
    else:
        raw = bearer_token(authorization) or token
        member = ensemble.projects.authenticate(pid, raw)
        token_hash = hash_secret(raw)
    return member, lambda: ensemble.projects.credential_current(pid, token_hash)


def _tickets(request: Request) -> StreamTickets:
    tickets: StreamTickets = request.app.state.stream_tickets
    return tickets


@router.post("/stream-ticket")
def stream_ticket(
    pid: str, request: Request, member: MemberDep, authorization: AuthorizationHeader = None
) -> dict[str, object]:
    """A single-use ticket, valid for a minute, to open a stream without putting the token in its URL."""
    ticket = _tickets(request).issue(pid, hash_secret(bearer_token(authorization)))
    return {"ticket": ticket, "expires_in": TICKET_SECONDS}


@router.get("/stream")
async def stream(
    pid: str,
    request: Request,
    ensemble: EnsembleDep,
    token: str = "",
    ticket: str = "",
    after: int = 0,
    authorization: AuthorizationHeader = None,
) -> StreamingResponse:
    """Live project events. Resumes from ``Last-Event-ID``/``after``; otherwise starts from now."""
    _, allowed = _member(request, ensemble, pid, authorization, token, ticket)
    cursor = _cursor(request, after)
    if cursor <= 0:
        cursor = ensemble.views.last_event_id(pid)

    def read() -> list[Frame]:
        nonlocal cursor
        events = ensemble.views.events(pid, cursor, BATCH)
        if events:
            cursor = events[-1]["id"]
        return [frame(e["type"], e, e["id"]) for e in events]

    return _response(_push(request.app.state.feed, request, read, allowed))


@router.get("/inbox/stream")
async def inbox_stream(
    pid: str,
    request: Request,
    ensemble: EnsembleDep,
    token: str = "",
    ticket: str = "",
    after: int | None = None,
    authorization: AuthorizationHeader = None,
) -> StreamingResponse:
    """The caller's notifications, live: ``notification`` frames (id = notification id) for new ones and
    ``read`` frames (``{"ids": [...]}``) when some are delivered or acknowledged, and one ``ready`` frame once
    the backlog has been sent. Resumes from
    ``Last-Event-ID`` or ``after`` (``after=0``: every unacknowledged one); with neither, starts from now."""
    member, allowed = _member(request, ensemble, pid, authorization, token, ticket)
    notifications = ensemble.notifications
    last_event_id = request.headers.get("last-event-id", "")
    if last_event_id.isdigit():
        cursor = int(last_event_id)
    elif after is not None:
        cursor = max(0, after)
    else:
        cursor = notifications.last_id(member)
    since = ensemble.clock()
    replaying = True

    def read() -> list[Frame]:
        nonlocal cursor, since, replaying
        checkpoint = ensemble.clock()
        frames: list[Frame] = []
        while True:  # drain the backlog in batches
            fresh = notifications.created_after(member, cursor, BATCH)
            frames += [frame("notification", n, n["id"]) for n in fresh]
            if fresh:
                cursor = fresh[-1]["id"]
            if len(fresh) < BATCH:
                break
        read_ids = notifications.read_since(member, since)
        since = checkpoint
        if read_ids:
            frames.append(frame("read", {"ids": read_ids}))
        if replaying:  # tells mirrors (the daemon's inbox) that the backlog is complete
            replaying = False
            frames.append(frame("ready", {"last_id": cursor}))
        return frames

    return _response(_push(request.app.state.feed, request, read, allowed))
