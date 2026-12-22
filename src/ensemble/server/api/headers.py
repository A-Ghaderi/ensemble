"""Security headers on every response, a strict Content-Security-Policy on the dashboard, and a cap on
request bodies.

The dashboard shows teammates' text. It never builds HTML from data (``web/js/dom.js``), and this policy is
the second wall: scripts, styles, images and connections from this server only, no inline script, no
plugins, and no other site may frame it (clickjacking). The API docs (``/api/docs``) load Swagger UI from
a CDN, so the policy covers the dashboard's own paths only.
"""

from __future__ import annotations

import json
import os
from typing import Any, Final

from starlette.types import Message, Scope

CSP: Final = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
    "font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
ALWAYS: Final = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
)
DASHBOARD: Final = (
    (b"content-security-policy", CSP.encode()),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-opener-policy", b"same-origin"),
)


def _dashboard(path: str) -> bool:
    return path == "/" or path.startswith("/static/")


class SecurityHeadersMiddleware:
    """Plain ASGI (not ``BaseHTTPMiddleware``) so live event streams pass through untouched."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = ALWAYS + (DASHBOARD if _dashboard(scope.get("path", "")) else ())

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                names = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = [*message.get("headers", []), *(h for h in extra if h[0] not in names)]
            await send(message)

        await self.app(scope, receive, with_headers)


DEFAULT_MAX_BODY: Final = 4 * 1024 * 1024
"""Largest request body accepted (``ENSEMBLE_MAX_BODY_BYTES``): a workspace report of 2000 files is far less."""


def max_body() -> int:
    try:
        return max(1024, int(os.environ.get("ENSEMBLE_MAX_BODY_BYTES") or DEFAULT_MAX_BODY))
    except ValueError:
        return DEFAULT_MAX_BODY


class BodyLimitMiddleware:
    """Refuse bodies over the cap with 413, before anything reads them: FastAPI parses a JSON body before it
    checks the caller's token, so without this anyone who can reach the server could exhaust its memory."""

    def __init__(self, app: Any, limit: int | None = None) -> None:
        self.app = app
        self.limit = limit or max_body()

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = next((v for k, v in scope.get("headers", []) if k == b"content-length"), None)
        if declared is not None and (not declared.isdigit() or int(declared) > self.limit):
            await _refuse(send, self.limit)
            return
        seen = 0
        started = refused = False

        async def counted() -> Message:
            nonlocal seen, refused
            if refused:
                return {"type": "http.disconnect"}
            message: Message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:
                    # answer now, then tell the app the client left: whatever it does next goes nowhere
                    refused = True
                    if not started:
                        await _refuse(send, self.limit)
                    return {"type": "http.disconnect"}
            return message

        async def tracking(message: Message) -> None:
            nonlocal started
            if refused:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, tracking)
        except Exception:
            if not refused:
                raise


async def _refuse(send: Any, limit: int) -> None:
    body = json.dumps({"detail": f"request body over {limit} bytes"}).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": 413, "headers": headers})
    await send({"type": "http.response.body", "body": body})
