"""Version handshake: refuse clients too old for this server, and tell every client the server's version."""

from __future__ import annotations

import json
from typing import Any

from ... import __version__, compat

Scope = dict[str, Any]
HEADER = b"x-ensemble-version"
EXEMPT = ("/api/v1/health",)
"""Always answered, so an old client can still learn the server's version and say what to do."""


class VersionMiddleware:
    """Plain ASGI (not ``BaseHTTPMiddleware``) so live event streams pass through untouched."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        agent = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"user-agent"), "")
        version = compat.client_version(agent)
        if (
            version is not None
            and path.startswith("/api/")
            and path not in EXEMPT
            and compat.older(version, compat.MIN_CLIENT)
        ):
            body = json.dumps(
                {"detail": compat.too_old_client(version, compat.MIN_CLIENT), "min_client": compat.MIN_CLIENT}
            ).encode()
            headers = [(b"content-type", b"application/json"), (HEADER, __version__.encode())]
            await send({"type": "http.response.start", "status": 426, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return

        async def tagged(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), (HEADER, __version__.encode())]}
            await send(message)

        await self.app(scope, receive, tagged)
