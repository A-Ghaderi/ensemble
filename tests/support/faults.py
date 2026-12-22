"""A TCP proxy in front of a real server that can be told to fail in the ways networks and servers fail."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

MODES = (
    "pass",
    "refuse",
    "reset",
    "blackhole",
    "slow",
    "http500",
    "http503",
    "garbage",
    "html",
    "huge",
    "truncated",
    "drip",
)
"""pass: forward. refuse: nothing listens. reset: accept, then close at once. blackhole: accept, read, never
answer. slow: forward after ``delay`` seconds. http500/http503: a server error. garbage: bytes that aren't
HTTP. html: a 200 that isn't JSON (a captive portal or a proxy's login page). huge: a 200 with 50 MB of JSON.
truncated: a 200 whose body stops halfway. drip: a byte every half second, forever."""

_CANNED = {
    "http500": b"HTTP/1.1 500 Internal Server Error\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}",
    "http503": b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 30\r\nContent-Length: 0\r\n\r\n",
    "garbage": b"\x00\xff\xfe SSH-2.0-OpenSSH_9.6 \x1b]0;owned\x07\x1b[2J\r\n not http at all",
    "html": b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 39\r\n\r\n"
    b"<html><body>Please sign in</body></html>",
    "truncated": b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 400\r\n\r\n{"text": "half a',
}


class FaultyProxy:
    def __init__(self, upstream_port: int) -> None:
        self.upstream_port = upstream_port
        self.mode = "pass"
        self.delay = 0.0
        self.connections = 0
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(64)
        self.port = int(self._listener.getsockname()[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self._stop = threading.Event()
        self._held: list[socket.socket] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        self._listener.settimeout(0.1)
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except (TimeoutError, OSError):
                continue
            self.connections += 1
            threading.Thread(target=self._serve, args=(conn, self.mode, self.delay), daemon=True).start()

    def _serve(self, conn: socket.socket, mode: str, delay: float) -> None:
        try:
            if mode in ("refuse", "reset"):
                # refuse: a closed port gives ECONNREFUSED; closing with SO_LINGER 0 sends a RST, the nearest
                # thing a live listener can do. Both reach the client as a connection error.
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
                conn.close()
                return
            if mode == "blackhole":
                self._held.append(conn)  # keep it open, never answer
                return
            conn.settimeout(5)
            request = _read_request(conn)
            if mode in _CANNED:
                conn.sendall(_CANNED[mode])
                if mode == "truncated":
                    time.sleep(30)  # the rest never comes: Content-Length promised more
                return
            if mode == "drip":
                conn.sendall(b"HTTP/1.1 200 OK\r\n")
                for _ in range(120):  # a header byte every half second: no single read ever times out
                    time.sleep(0.5)
                    conn.sendall(b"X")
                return
            if mode == "huge":
                body = b'{"text": "' + b"x" * 50_000_000 + b'"}'
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body)
                )
                conn.sendall(body)
                return
            if mode == "slow":
                time.sleep(delay)
            with socket.create_connection(("127.0.0.1", self.upstream_port), timeout=10) as up:
                up.sendall(request)
                while chunk := up.recv(65536):
                    conn.sendall(chunk)
        except OSError:
            pass
        finally:
            if mode != "blackhole":
                conn.close()

    def close(self) -> None:
        self._stop.set()
        self._listener.close()
        for conn in self._held:
            conn.close()


def _read_request(conn: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            return data
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            length = int(value.strip())
    while len(body) < length:
        chunk = conn.recv(65536)
        if not chunk:
            break
        body += chunk
    # one request per connection keeps the proxy simple
    head = (
        b"\r\n".join(line for line in head.split(b"\r\n") if not line.lower().startswith(b"connection:"))
        + b"\r\nConnection: close"
    )
    return head + b"\r\n\r\n" + body


@contextmanager
def faulty_proxy(upstream_url: str) -> Iterator[FaultyProxy]:
    proxy = FaultyProxy(int(upstream_url.rsplit(":", 1)[1]))
    try:
        yield proxy
    finally:
        proxy.close()
