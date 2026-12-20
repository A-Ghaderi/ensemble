"""A minimal Server-Sent Events reader over ``http.client`` (stdlib only)."""

from __future__ import annotations

import http.client
import json
import urllib.parse
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from .. import __version__


@dataclass(frozen=True)
class Event:
    event: str
    data: Any
    id: str | None = None


class StreamError(Exception):
    def __init__(self, detail: str, status: int = 0) -> None:
        super().__init__(detail)
        self.status = status


def connect(url: str, headers: Mapping[str, str], timeout: float) -> http.client.HTTPResponse:
    """Open the stream. *timeout* bounds each read: the server sends keep-alives well within it."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise StreamError(f"unsupported stream URL {url!r}")
    connection_class = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = connection_class(parts.hostname, parts.port, timeout=timeout)
    target = parts.path + (f"?{parts.query}" if parts.query else "")
    try:
        conn.request(
            "GET",
            target,
            headers={"Accept": "text/event-stream", "User-Agent": f"ensemble-daemon/{__version__}", **headers},
        )
        response = conn.getresponse()
    except OSError as error:
        conn.close()
        raise StreamError(str(error)) from None
    if response.status != 200:
        detail = response.read(2000).decode(errors="replace")
        conn.close()
        raise StreamError(f"HTTP {response.status}: {detail}", response.status)
    return response


def events(response: http.client.HTTPResponse) -> Iterator[Event]:
    """Parse frames until the server closes the stream (raises ``OSError`` on a read timeout)."""
    name, event_id = "message", None
    data: list[str] = []
    while True:
        raw = response.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            if data:
                text = "\n".join(data)
                try:
                    payload: Any = json.loads(text)
                except ValueError:
                    payload = text
                yield Event(name, payload, event_id)
            name, data, event_id = "message", [], None
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            name = value
        elif field == "data":
            data.append(value)
        elif field == "id":
            event_id = value
