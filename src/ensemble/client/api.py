"""Typed, stdlib-only HTTP client for the Ensemble API (see docs/ARCHITECTURE.md §8).

Stdlib-only on purpose: hooks import this on every tool call, so it must start fast and can never
fail on a missing third-party dependency.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Final

from .. import __version__
from ..redact import redact
from .config import Config
from .errors import ApiError, Unreachable

__all__ = ["JSON", "USER_AGENT", "ApiError", "Client", "Unreachable"]

USER_AGENT = f"ensemble-client/{__version__}"

JSON = dict[str, Any]
"""A decoded JSON object, as returned by the API."""

MAX_RESPONSE_BYTES: Final = 16 * 1024 * 1024
"""The most of one answer a client reads (an export may ask for more): a broken or hostile server can't
fill the memory of every hook."""
OUTAGE_SECONDS: Final = 30.0
"""How long a client that remembers outages (hooks) skips a server whose last failure cost time."""
SLOW_FAILURE_SECONDS: Final = 1.0
"""A failure that took at least this long is remembered; a refused connection costs nothing, so a
restarted server is used again at once."""


FREE_TEXT_KEYS = frozenset(
    {"body", "title", "description", "message", "reason", "focus", "handoff_note", "note", "text", "summary"}
)
"""Fields people and agents write freely: secrets are redacted from them before they leave the machine."""
FOLDER_KEYS = frozenset({"cwd", "root"})
"""Fields naming a local folder: sent as an opaque id (the same folder, the same id), never the path."""
PLACE_PREFIX = "dir:"


def place(path: str, salt: str) -> str:
    """A local folder as it leaves the machine: equal for the same folder in the same project, and
    revealing neither the path nor the user name in it."""
    if not path or path.startswith(PLACE_PREFIX):
        return path
    digest = hashlib.sha256(f"{salt}\0{os.path.realpath(path)}".encode()).hexdigest()
    return PLACE_PREFIX + digest[:24]


def outgoing(value: Any, salt: str) -> Any:
    """*value* as it may leave the machine: secrets redacted from free text, folders made opaque, and
    the machine's name left out."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in FREE_TEXT_KEYS and isinstance(item, str):
                out[key] = redact(item)
            elif key in FOLDER_KEYS and isinstance(item, str):
                out[key] = place(item, salt)
            elif key == "host" and isinstance(item, str):
                out[key] = ""
            else:
                out[key] = outgoing(item, salt)
        return out
    if isinstance(value, list):
        return [outgoing(item, salt) for item in value]
    return value


_UNPRINTABLE: Final = dict.fromkeys(
    [*range(0x09), 0x0B, 0x0C, *range(0x0E, 0x20), *range(0x7F, 0xA0), *range(0x200B, 0x2010),
     *range(0x202A, 0x202F), *range(0x2060, 0x2065), *range(0x2066, 0x206A), 0xFEFF]
)  # fmt: skip
"""Control characters (terminal escapes) and invisible or direction-changing ones: never in a server's
answer by design, so the server stores none, and the client drops any a server sends anyway."""


def incoming(value: Any) -> Any:
    """A server's answer with every string made printable (see ``_UNPRINTABLE``): what reaches a terminal,
    an editor or an agent can't move the cursor, rewrite the screen, hide text or reverse its direction."""
    if isinstance(value, str):
        return value.translate(_UNPRINTABLE)
    if isinstance(value, dict):
        return {incoming(k): incoming(v) for k, v in value.items()}
    if isinstance(value, list):
        return [incoming(v) for v in value]
    return value


class _TooLarge(OSError):
    pass


def _fetch(req: urllib.request.Request, timeout: float, max_bytes: int) -> bytes:
    """The body of *req*'s answer, in at most *timeout* seconds overall and *max_bytes* bytes.

    urllib's own timeout covers each read, not the request: a server that sends a byte now and then
    would hold the caller for as long as it likes. The request runs in a daemon thread, so a hook
    returns on time and exits; the thread ends with the process, or when the server finally stops.
    """
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (scheme checked in Client)
                raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise _TooLarge(f"answer larger than {max_bytes // (1024 * 1024)} MB")
            box["raw"] = raw
        except BaseException as e:  # handed to the caller as it is
            box["error"] = e

    worker = threading.Thread(target=work, name="ensemble-http", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"no complete answer within {timeout:g}s")
    if "error" in box:
        raise box["error"]
    return bytes(box["raw"])


class Client:
    def __init__(
        self, server: str, project_id: str = "", token: str = "", timeout: float = 10.0, repo: str = ""
    ) -> None:
        self.server = server.rstrip("/")
        if urllib.parse.urlsplit(self.server).scheme not in ("http", "https"):
            raise ApiError(0, f"server URL must start with http:// or https:// (got {server!r})")
        self.project_id = project_id
        self.token = token
        self.timeout = timeout
        self.prefix = f"{repo}/" if repo else ""
        """In a project of several repositories, this one's paths are sent as ``<repo>/<path>``."""
        self.outage_file: str | None = None
        """Where a client that remembers outages (see :meth:`remember_outages`) notes the last slow failure."""

    @classmethod
    def from_config(cls, cfg: Config, timeout: float = 10.0) -> Client:
        return cls(cfg.server, cfg.project_id, cfg.token, timeout, repo=cfg.repo)

    def remember_outages(self, directory: str) -> Client:
        """After a failure that cost time (a server that hangs, a network that drops packets), fail at once
        for :data:`OUTAGE_SECONDS` instead of waiting again: for hooks, which run before and after every
        tool call. Any success forgets it."""
        digest = hashlib.sha1(self.server.encode()).hexdigest()[:16]  # noqa: S324 (a file name)
        self.outage_file = os.path.join(directory, f"down-{digest}")
        return self

    def _known_down(self) -> bool:
        if not self.outage_file:
            return False
        try:
            return time.time() - os.path.getmtime(self.outage_file) < OUTAGE_SECONDS
        except OSError:
            return False

    def _note_outage(self, started: float) -> None:
        if self.outage_file and time.monotonic() - started >= SLOW_FAILURE_SECONDS:
            with contextlib.suppress(OSError):
                os.makedirs(os.path.dirname(self.outage_file), exist_ok=True)
                with open(self.outage_file, "w", encoding="utf-8"):
                    pass

    def _forget_outage(self) -> None:
        if self.outage_file:
            with contextlib.suppress(OSError):
                os.remove(self.outage_file)

    # ----------------------------------------------------------- paths of a multi-repo project
    def to_project(self, path: str) -> str:
        """A repo-relative path or pattern as the project knows it."""
        if not self.prefix or not path or path.startswith(self.prefix):
            return path
        return self.prefix + path.lstrip("/")

    def to_repo(self, path: str) -> str:
        """A project path back to this repository's own (others' paths are left as they are)."""
        return path[len(self.prefix) :] if self.prefix and path.startswith(self.prefix) else path

    def _paths(self, body: dict[str, Any], *keys: str) -> dict[str, Any]:
        if not self.prefix:
            return body
        out = dict(body)
        for key in keys:
            value = out.get(key)
            if isinstance(value, str):
                out[key] = self.to_project(value)
            elif isinstance(value, list):
                out[key] = [self.to_project(v) if isinstance(v, str) else v for v in value]
        return out

    # ----------------------------------------------------------- transport
    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
        token: str | None = None,
        timeout: float | None = None,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> Any:
        if self._known_down():
            raise Unreachable(f"Ensemble server at {self.server} timed out moments ago; not waiting again yet")
        url = self.server + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean, doseq=True)
        data = None
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if body is not None:
            data = json.dumps(outgoing(body, self.project_id or self.server)).encode()
            headers["Content-Type"] = "application/json"
        tok = self.token if token is None else token
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        # The URL scheme is restricted to http(s) in __init__.
        req = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310
        started = time.monotonic()
        try:
            raw = _fetch(req, timeout or self.timeout, max_bytes)
        except urllib.error.HTTPError as e:
            try:
                parsed = json.loads(e.read(65536) or b"{}")
            except (ValueError, OSError):
                parsed = None
            detail = parsed.get("detail", e.reason) if isinstance(parsed, dict) else str(e.reason)
            if isinstance(detail, list):  # pydantic validation errors
                detail = "; ".join(f"{'.'.join(str(x) for x in d.get('loc', []))}: {d.get('msg')}" for d in detail)
            raise ApiError(e.code, incoming(str(detail))) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as e:
            self._note_outage(started)
            reason = incoming(str(getattr(e, "reason", e)))[:200]  # it may quote the server's bytes
            raise Unreachable(f"cannot reach Ensemble server at {self.server}: {reason}") from None
        self._forget_outage()
        if not raw:
            return None
        try:
            return incoming(json.loads(raw))
        except ValueError:
            raise ApiError(
                0, f"{self.server} answered with something that isn't Ensemble's JSON (a proxy or a login page?)"
            ) from None

    def _object(self, method: str, path: str, body: Any = None, **kw: Any) -> JSON:
        result = self.request(method, path, body, **kw)
        if not isinstance(result, dict):
            raise ApiError(0, f"unexpected response from {path}: expected an object")
        return result

    def _list(self, method: str, path: str, body: Any = None, **kw: Any) -> list[JSON]:
        result = self.request(method, path, body, **kw)
        if not isinstance(result, list):
            raise ApiError(0, f"unexpected response from {path}: expected a list")
        return result

    def _p(self, suffix: str) -> str:
        if not self.project_id:
            raise ApiError(0, "no project configured")
        return f"/api/v1/p/{self.project_id}{suffix}"

    # ----------------------------------------------------------- public / admin
    def health(self) -> JSON:
        return self._object("GET", "/api/v1/health")

    def create_project(
        self, admin_token: str, name: str, policy: str = "guarded", admin_name: str | None = None
    ) -> JSON:
        return self._object(
            "POST",
            "/api/v1/admin/projects",
            {"name": name, "policy": policy, "admin_name": admin_name},
            token=admin_token,
        )

    def github_auth(self) -> JSON:
        return self._object("GET", "/api/v1/auth/github", token="")

    def github_login(self, project_id: str, access_token: str, name: str | None = None) -> JSON:
        body = {"project_id": project_id, "access_token": access_token, "name": name}
        return self._object("POST", "/api/v1/login/github", body, token="")

    def join(self, project_id: str, join_code: str, name: str) -> JSON:
        return self._object(
            "POST", "/api/v1/join", {"project_id": project_id, "join_code": join_code, "name": name}, token=""
        )

    # ----------------------------------------------------------- project
    def me(self) -> JSON:
        return self._object("GET", self._p("/me"))

    def rotate_join_code(self) -> JSON:
        return self._object("POST", self._p("/join-code"), {})

    def rotate_token(self) -> JSON:
        return self._object("POST", self._p("/me/token"), {})

    def revoke(self, name: str) -> JSON:
        return self._object("POST", self._p(f"/members/{urllib.parse.quote(name, safe='')}/revoke"), {})

    def status(self) -> JSON:
        return self._object("GET", self._p("/status"))

    def alerts(self) -> list[JSON]:
        return self._list("GET", self._p("/alerts"))

    def set_alert(self, channel: str, url: str, min_severity: str = "high") -> JSON:
        return self._object("PUT", self._p(f"/alerts/{channel}"), {"url": url, "min_severity": min_severity})

    def remove_alert(self, channel: str) -> JSON:
        return self._object("DELETE", self._p(f"/alerts/{channel}"))

    def test_alert(self, channel: str) -> JSON:
        return self._object("POST", self._p(f"/alerts/{channel}/test"), {})

    def update_settings(self, **changes: Any) -> JSON:
        return self._object("PATCH", self._p("/settings"), changes)

    def upsert_session(self, **body: Any) -> JSON:
        return self._object("POST", self._p("/sessions"), body)

    def resolve_session(self, cwd: str) -> JSON:
        return self._object("POST", self._p("/sessions/resolve"), {"cwd": cwd})

    def heartbeat(self, session_id: str, **body: Any) -> JSON:
        return self._object("POST", self._p(f"/sessions/{session_id}/heartbeat"), body)

    def end_session(self, session_id: str) -> JSON:
        return self._object("POST", self._p(f"/sessions/{session_id}/end"), {})

    def declare_intent(self, **body: Any) -> JSON:
        return self._object("POST", self._p("/intents"), self._paths(body, "scope"))

    def update_intent(self, intent_id: str, **body: Any) -> JSON:
        return self._object("PATCH", self._p(f"/intents/{intent_id}"), self._paths(body, "scope"))

    def list_intents(self, status: str | None = None) -> list[JSON]:
        return self._list("GET", self._p("/intents"), params={"status": status})

    def claim(self, **body: Any) -> JSON:
        return self._object("POST", self._p("/claims"), self._paths(body, "patterns"))

    def release(self, **body: Any) -> JSON:
        return self._object("POST", self._p("/claims/release"), self._paths(body, "patterns"))

    def list_claims(self) -> list[JSON]:
        return self._list("GET", self._p("/claims"))

    def check(
        self,
        path: str,
        symbols: list[str] | None = None,
        session_id: str | None = None,
        timeout: float | None = None,
        notify: bool = True,
    ) -> JSON:
        """``notify=True`` means this is a real edit attempt (holders of a blocking claim are told)."""
        return self._object(
            "POST",
            self._p("/check"),
            {"path": self.to_project(path), "symbols": symbols or [], "session_id": session_id, "notify": notify},
            timeout=timeout,
        )

    def check_batch(self, paths: list[str], session_id: str | None = None) -> JSON:
        body = {"paths": [self.to_project(p) for p in paths], "session_id": session_id}
        result = self._object("POST", self._p("/check/batch"), body)
        if self.prefix and isinstance(result.get("results"), dict):  # keyed as asked
            result["results"] = {self.to_repo(k): v for k, v in result["results"].items()}
        return result

    def record_edit(self, timeout: float | None = None, **body: Any) -> JSON:
        return self._object("POST", self._p("/edits"), self._paths(body, "path", "imports"), timeout=timeout)

    def file_history(self, path: str) -> JSON:
        return self._object("GET", self._p("/files"), params={"path": self.to_project(path)})

    def request_handoff(self, path: str, message: str = "", session_id: str | None = None) -> JSON:
        body = {"path": self.to_project(path), "message": message, "session_id": session_id}
        return self._object("POST", self._p("/handoff"), body)

    def send_message(self, to: str, body: str, session_id: str | None = None) -> JSON:
        return self._object("POST", self._p("/messages"), {"to": to, "body": body, "session_id": session_id})

    def notifications(
        self,
        session_id: str | None = None,
        mark_delivered: bool = False,
        include_delivered: bool = False,
        limit: int = 50,
        timeout: float | None = None,
    ) -> list[JSON]:
        return self._list(
            "GET",
            self._p("/notifications"),
            params={
                "session_id": session_id,
                "mark_delivered": str(mark_delivered).lower(),
                "include_delivered": str(include_delivered).lower(),
                "limit": limit,
            },
            timeout=timeout,
        )

    def mark_delivered(self, ids: list[int], timeout: float | None = None) -> JSON:
        return self._object("POST", self._p("/notifications/delivered"), {"ids": ids}, timeout=timeout)

    def report_workspace(self, key: str, report: JSON, timeout: float | None = None) -> JSON:
        if self.prefix and isinstance(report.get("files"), dict):
            report = {**report, "files": {self.to_project(k): v for k, v in report["files"].items()}}
        return self._object("PUT", self._p(f"/workspaces/{urllib.parse.quote(key, safe='')}"), report, timeout=timeout)

    def remove_workspace(self, key: str) -> JSON:
        return self._object("DELETE", self._p(f"/workspaces/{urllib.parse.quote(key, safe='')}"))

    def merge_risks(self) -> list[JSON]:
        return self._list("GET", self._p("/merge-risks"))

    def workspaces(self) -> list[JSON]:
        return self._list("GET", self._p("/workspaces"))

    def stream_url(self, path: str, after: int | None = None) -> str:
        """URL of a Server-Sent Events endpoint (``/stream`` or ``/inbox/stream``) for this project."""
        query = f"?after={after}" if after is not None else ""
        return self.server + self._p(path) + query

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def ack(self, ids: list[int]) -> JSON:
        return self._object("POST", self._p("/notifications/ack"), {"ids": ids})

    def rate_warning(self, ref: str, useful: bool, reason: str = "") -> JSON:
        return self._object("POST", self._p("/feedback"), {"ref": ref, "useful": useful, "reason": reason})

    def feedback_summary(self, days: float = 30) -> JSON:
        return self._object("GET", self._p("/feedback"), params={"days": days})

    def my_warnings(self, days: float = 7) -> list[JSON]:
        return self._list("GET", self._p("/feedback/mine"), params={"days": days})

    def export(self, everything: bool = False) -> JSON:
        return self._object(
            "GET", self._p("/export"), params={"all": "true" if everything else "false"}, max_bytes=1024**3, timeout=120
        )

    def forget(self, name: str = "") -> JSON:
        return self._object("POST", self._p("/forget"), {"name": name})

    def mute(self, path: str = "", member: str = "", kind: str = "", minutes: float = 240) -> JSON:
        return self._object(
            "POST", self._p("/mutes"), {"path": path, "member": member, "kind": kind, "minutes": minutes}
        )

    def mutes(self) -> list[JSON]:
        return self._list("GET", self._p("/mutes"))

    def unmute(self, mute_id: int | None = None) -> JSON:
        return self._object("DELETE", self._p("/mutes" if mute_id is None else f"/mutes/{mute_id}"))

    def record_decision(self, title: str, body: str = "", tags: list[str] | None = None) -> JSON:
        return self._object("POST", self._p("/decisions"), {"title": title, "body": body, "tags": tags or []})

    def list_decisions(self, q: str | None = None, include_superseded: bool = False) -> list[JSON]:
        return self._list(
            "GET", self._p("/decisions"), params={"q": q, "include_superseded": str(include_superseded).lower()}
        )

    def update_decision(self, decision_id: str, status: str) -> JSON:
        return self._object("PATCH", self._p(f"/decisions/{decision_id}"), {"status": status})

    def briefing(self, session_id: str | None = None, timeout: float | None = None) -> str:
        return str(
            self._object("GET", self._p("/briefing"), params={"session_id": session_id}, timeout=timeout)["text"]
        )

    def digest(self, hours: float = 24.0) -> JSON:
        return self._object("GET", self._p("/digest"), params={"hours": hours})

    def events(self, after: int = 0, limit: int = 100) -> list[JSON]:
        return self._list("GET", self._p("/events"), params={"after": after, "limit": limit})
