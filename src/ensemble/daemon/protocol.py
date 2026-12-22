"""The local wire protocol between hooks (or the CLI) and a checkout's daemon (stdlib only).

One request per connection: the client sends a single JSON object terminated by a newline and reads
a single JSON object back. Requests are small and answered from memory, so a round trip costs about a
millisecond; the client still uses a short timeout so a wedged daemon can never stall an agent.

Requests (``op``):

* ``hello``: liveness and identity.
* ``updates``: pop the notifications pending for a session (``session``) and mark them delivered;
  ``min_severity`` restricts to urgent ones (the Stop hook).
* ``expect``: a hooked session is about to edit ``path`` (so the watcher won't report it twice).
* ``edited``: a hooked session finished editing ``path`` and reported it itself.
* ``send``: forward a write to the server in the background (``action`` is ``record_edit`` or
  ``heartbeat``, ``body`` its arguments), so edit and prompt hooks need no network round trip.
* ``status``: a one-line summary for status lines, plus counts.
* ``stop``: shut down.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Mapping
from typing import Any, Final, Literal

Op = Literal["hello", "updates", "expect", "edited", "send", "status", "stop"]
OPS: Final[frozenset[str]] = frozenset({"hello", "updates", "expect", "edited", "send", "status", "stop"})
SEND_ACTIONS: Final[frozenset[str]] = frozenset({"record_edit", "heartbeat"})
"""Writes hooks may hand to the daemon: their answers don't change what the hook prints."""
DEFAULT_TIMEOUT: Final = 0.5
MAX_MESSAGE: Final = 1 << 20

Message = dict[str, Any]


def encode(message: Mapping[str, Any]) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode() + b"\n"


def decode(raw: bytes) -> Message:
    data = json.loads(raw) if raw.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def read_line(conn: socket.socket) -> bytes:
    """Read up to and including the first newline (bounded by :data:`MAX_MESSAGE`)."""
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = conn.recv(65536)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
        if b"\n" in chunk or size > MAX_MESSAGE:
            break
    return b"".join(chunks).split(b"\n", 1)[0]


def ask(socket_path: str, request: Mapping[str, Any], timeout: float = DEFAULT_TIMEOUT) -> Message | None:
    """Send one request to the daemon at *socket_path*; ``None`` if there is no daemon or it misbehaves."""
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        return None  # no Unix sockets (Windows): no daemon either
    try:
        with socket.socket(family, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(socket_path)
            conn.sendall(encode(request))
            return decode(read_line(conn))
    except (OSError, ValueError):
        return None
