"""The per-checkout daemon: keeps the team's state local and live (stdlib only).

Threads, each with one job:

* **socket**: answers hooks and the CLI over a Unix socket (:mod:`.protocol`), from memory;
* **inbox**: holds the inbox stream open and mirrors undelivered notifications (:mod:`.inbox`);
* **watcher**: polls git for edits no hooked agent made and keeps the workspace report current;
* **outbox**: sends everything to the server in the background, with retries (:mod:`.outbox`).

Exactly one daemon runs per checkout (an ``fcntl`` lock on the runtime directory's lock file); it
exits after :data:`IDLE_EXIT` without any hook or file activity, when the checkout (or its
``.ensemble/config.json``) disappears, when the server rejects its credentials, or when asked to stop.
An unreachable server is not a reason to exit: it reconnects with backoff.
"""

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import socket
import socketserver
import threading
import time
from collections.abc import Callable
from typing import Any, Final

from .. import __version__, compat
from ..client import ApiError, Client, Config
from ..domain import EXTERNAL_EDIT_TOOL, SEVERITIES, WORKSPACE_SESSION_PREFIX
from ..paths import REPO_CONFIG_DIR, REPO_CONFIG_FILE
from ..redact import redact, shared_interface
from . import gitsync, protocol, sse
from .gitstate import Git, GitError, WorkingSet, working_set
from .inbox import Inbox
from .outbox import Outbox
from .runtime import Runtime, ensure_private_dir
from .watcher import ExternalEdit, Watcher

IDLE_EXIT: Final = 12 * 3600.0
ACTIVE_INTERVAL: Final = 1.0
IDLE_INTERVAL: Final = 3.0
ACTIVE_WINDOW: Final = 60.0
"""Poll every :data:`ACTIVE_INTERVAL` for this long after the last change, then slow down."""
MAX_WATCH_SHARE: Final = 0.1
"""The most of one CPU core the watcher's scans may take: in a big repository ``git status`` is slow,
so the scans space out instead of keeping a core busy."""
REPORT_MIN_INTERVAL: Final = 3.0
REPORT_REFRESH: Final = 120.0
"""Recompute the working set this often even without local changes (``git fetch`` moves the base)."""
REPORT_KEEPALIVE: Final = 1800.0
STREAM_READ_TIMEOUT: Final = 45.0
"""Longer than the server's keep-alive interval (15 s): a silent stream this long is dead."""
RECONNECT: Final = (1.0, 2.0, 5.0, 10.0, 30.0)
URGENT: Final = "high"
EXTERNAL_FOCUS: Final = "Editing outside a coding agent (editor, script or another tool)"
AGENT_TURN_WINDOW: Final = 600.0
"""How long after a hooked session was last heard from (without going idle) it counts as mid-turn."""
SYNC_ACTIVE_WINDOW: Final = 600.0
"""Sync every :data:`.gitsync.SYNC_ACTIVE` seconds this long after the last activity, then less often."""
SHELL_EDIT_TOOL: Final = "shell"
"""Tool recorded for a change a hooked agent made without an edit tool (a script, ``sed``, a generator)."""

log = logging.getLogger("ensemble.daemon")
BUILD: Final = compat.build()
"""The install this daemon started from: hooks restart a daemon left over from before an update."""


def watch_interval(active: bool, scan_seconds: float) -> float:
    """Seconds to the next scan: every second while files change, every three when quiet, and never so
    often that scanning takes more than :data:`MAX_WATCH_SHARE` of the time."""
    return max(ACTIVE_INTERVAL if active else IDLE_INTERVAL, scan_seconds / MAX_WATCH_SHARE - scan_seconds)


class AlreadyRunning(Exception):
    pass


class Daemon:
    def __init__(
        self,
        cfg: Config,
        runtime: Runtime,
        *,
        client: Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        idle_exit: float = IDLE_EXIT,
    ) -> None:
        self.cfg = cfg
        self.runtime = runtime
        self.client = client or Client.from_config(cfg, timeout=10.0)
        self.clock = clock
        self.idle_exit = idle_exit
        self.git = Git(runtime.root)
        self.watcher = Watcher(self.git, clock)
        self.inbox = Inbox()
        self.outbox = Outbox()
        self.stopping = threading.Event()
        self.started = clock()
        self.last_activity = clock()
        self.last_change = clock()
        self._session_id: str | None = None
        self._session_lock = threading.Lock()
        self._turns: dict[str, float] = {}
        self._turns_lock = threading.Lock()
        """Hooked agent sessions in this checkout that are mid-turn: session id → last heard from."""
        self._report_fingerprint: tuple[Any, ...] | None = None
        self._reported_at = -1e9
        self._computed_at = -1e9
        self.risks: list[dict[str, Any]] = []
        self.external_edits = 0
        self.stream_error: str | None = None
        self._lock_file: Any = None
        self._server: socketserver.BaseServer | None = None
        self._threads: list[threading.Thread] = []
        self._serving = False
        self.sync_remote: str | None = gitsync.sync_remote(cfg, runtime.root)
        """With git sync on (``.ensemble/team.json``) and this machine's server, the remote to sync through."""

    # ------------------------------------------------------------------ lifecycle
    def acquire(self) -> None:
        """Take the checkout's lock (raises :class:`AlreadyRunning`) and bind the socket."""
        import fcntl  # noqa: PLC0415 (Unix only; imported here so the module imports anywhere)

        ensure_private_dir(self.runtime.directory)
        lock_file = open(self.runtime.lock_path, "a+", encoding="utf-8")  # noqa: SIM115 (held for our lifetime)
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_file.close()
            raise AlreadyRunning(self.runtime.root) from None
        lock_file.seek(0)
        lock_file.truncate()
        lock_file.write(str(os.getpid()))
        lock_file.flush()
        self._lock_file = lock_file
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.runtime.socket_path)  # stale: whoever made it no longer holds the lock
        self._server = _SocketServer(self.runtime.socket_path, self)
        os.chmod(self.runtime.socket_path, 0o600)

    def start(self, *, watch: bool = True) -> None:
        """Acquire, then run every thread in the background (:meth:`run` blocks instead).

        ``watch=False`` leaves the watcher to the caller (tests drive :meth:`tick` themselves).
        """
        if self._server is None:
            self.acquire()
        server = self._server
        if server is None:
            raise RuntimeError("daemon socket is not bound")
        for name, target in (
            ("socket", server.serve_forever),
            ("inbox", self._inbox_loop),
            ("watcher", self._watch_loop if watch else None),
            ("outbox", self.outbox.run),
            ("sync", self._sync_loop if self.sync_remote else None),
        ):
            if target is None:
                continue
            thread = threading.Thread(target=target, name=f"ensemble-{name}", daemon=True)
            thread.start()
            self._threads.append(thread)
            self._serving = self._serving or name == "socket"
        log.info("daemon %s started for %s (pid %d)", self.runtime.key, self.runtime.root, os.getpid())

    def run(self) -> None:
        self.start()
        try:
            while not self.stopping.wait(5.0):
                if self.clock() - max(self.last_activity, self.last_change) > self.idle_exit:
                    log.info("idle for %.0f s: exiting", self.idle_exit)
                    break
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()

    def stop(self) -> None:
        self.stopping.set()

    def shutdown(self) -> None:
        self.stopping.set()
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.runtime.socket_path)  # first: from now on clients see "no daemon"
        if self._server is not None:
            if self._serving:
                self._server.shutdown()  # waits for serve_forever, so only when it was started
            self._server.server_close()
            self._server = None
        self.outbox.drain(3.0)
        self.outbox.close()
        if self._lock_file is not None:
            self._lock_file.close()
            self._lock_file = None
        log.info("daemon %s stopped", self.runtime.key)

    # ------------------------------------------------------------------ requests
    def handle(self, request: protocol.Message) -> protocol.Message:
        op = request.get("op")
        if op not in protocol.OPS:
            return {"ok": False, "error": f"unknown op {op!r}"}
        if op != "status":
            self.last_activity = self.clock()
        if op == "hello":
            return {
                "ok": True,
                "pid": os.getpid(),
                "key": self.runtime.key,
                "root": self.runtime.root,
                "version": __version__,
                "build": BUILD,
                "project_id": self.cfg.project_id,
                "inbox_live": self.inbox.live,
            }
        if op == "updates":
            return self._updates(request)
        if op in ("expect", "edited"):
            path = request.get("path")
            if not isinstance(path, str) or not path:
                return {"ok": False, "error": "path required"}
            (self.watcher.expect if op == "expect" else self.watcher.edited)(path)
            if op == "edited":
                self.last_change = self.clock()
                self.watcher.changed = True
            return {"ok": True}
        if op == "send":
            return self._send(request)
        if op == "status":
            return {"ok": True, **self.status()}
        self.stop()
        return {"ok": True}

    def _send(self, request: protocol.Message) -> protocol.Message:
        action, body = request.get("action"), request.get("body")
        if action not in protocol.SEND_ACTIONS or not isinstance(body, dict):
            return {"ok": False, "error": "unsupported send"}
        if not self.inbox.live:  # the server is probably unreachable: let the hook decide (fail open/closed)
            return {"ok": False, "offline": True}
        self._heard(body)
        if action == "record_edit":
            path = body.get("path")
            if isinstance(path, str):
                self.watcher.edited(path)
                self.last_change = self.clock()
            self.outbox.put(lambda: self.client.record_edit(**body))
        else:
            session_id = str(body.pop("session_id", ""))
            self.outbox.put(lambda: self.client.heartbeat(session_id, **body), key=f"heartbeat:{session_id}")
        return {"ok": True}

    def _updates(self, request: protocol.Message) -> protocol.Message:
        if not self.inbox.live:
            return {"ok": False, "offline": True, "error": self.stream_error or "inbox not connected"}
        min_severity = request.get("min_severity")
        if min_severity not in SEVERITIES:
            min_severity = None
        session = request.get("session")
        if isinstance(session, str) and session:
            self._heard({"session_id": session})
        limit = request.get("limit")
        notes = self.inbox.take(
            session if isinstance(session, str) else None,
            min_severity,
            limit if isinstance(limit, int) and 0 < limit <= 200 else 20,
        )
        if notes:
            ids = [note["id"] for note in notes]
            self.outbox.put(lambda: self.client.mark_delivered(ids))
        return {"ok": True, "notes": notes}

    def status(self) -> dict[str, Any]:
        pending = self.inbox.count()
        urgent = self.inbox.count(URGENT)
        high_risks = [r for r in self.risks if r.get("severity") in ("high", "block")]
        return {
            "inbox_live": self.inbox.live,
            "pending": pending,
            "urgent": urgent,
            "risks": len(self.risks),
            "high_risks": len(high_risks),
            "external_edits": self.external_edits,
            "outbox": len(self.outbox),
            "uptime": round(self.clock() - self.started),
            "text": status_text(self.inbox.live, pending, urgent, high_risks),
        }

    # ------------------------------------------------------------------ inbox stream
    def _inbox_loop(self) -> None:
        attempt = 0
        headers = self.client.auth_headers()
        while not self.stopping.is_set():
            try:
                response = sse.connect(self.client.stream_url("/inbox/stream", after=0), headers, STREAM_READ_TIMEOUT)
            except sse.StreamError as error:
                self._stream_down(str(error))
                if error.status in (401, 403, 404):
                    log.error("inbox stream refused (%s): stopping", error)
                    self.stop()
                    return
                attempt = self._backoff(attempt)
                continue
            self.inbox.reset()
            attempt = 0
            try:
                for event in sse.events(response):
                    if self.stopping.is_set():
                        break
                    self._on_event(event)
            except OSError as error:
                self._stream_down(f"stream interrupted: {error}")
            finally:
                response.close()
            self.inbox.offline()
            attempt = self._backoff(attempt)

    def _on_event(self, event: sse.Event) -> None:
        if event.event == "notification" and isinstance(event.data, dict):
            self.inbox.add(event.data)
            if event.data.get("kind") == "merge_risk":  # a teammate's change created one: refresh ours
                self.outbox.put(self._refresh_risks, key="risks")
        elif event.event == "read" and isinstance(event.data, dict):
            ids = event.data.get("ids")
            if isinstance(ids, list):
                self.inbox.read([i for i in ids if isinstance(i, int)])
        elif event.event == "ready":
            self.inbox.ready()
            self.stream_error = None
            log.info("inbox live (%d pending)", self.inbox.count())

    def _stream_down(self, reason: str) -> None:
        if reason != self.stream_error:
            log.warning("inbox offline: %s", reason)
        self.stream_error = reason
        self.inbox.offline()

    def _backoff(self, attempt: int) -> int:
        self.stopping.wait(RECONNECT[min(attempt, len(RECONNECT) - 1)])
        return attempt + 1

    # ------------------------------------------------------------------ watcher
    def _sync_loop(self) -> None:
        """Git sync (no team server): share this member's work and mirror teammates', every few seconds."""
        try:
            syncer = gitsync.Syncer(self.cfg, self.runtime.root, self.sync_remote or "origin")
        except gitsync.SyncError as error:
            log.warning("git sync off: %s", error)
            return
        while not self.stopping.is_set():
            try:
                report = syncer.round()
                for problem in report.problems:
                    log.warning("git sync: %s", problem)
            except Exception:  # a bad round must not end the loop
                log.exception("git sync round failed")
            active = self.clock() - max(self.last_activity, self.last_change) < SYNC_ACTIVE_WINDOW
            self.stopping.wait(gitsync.SYNC_ACTIVE if active else gitsync.SYNC_IDLE)

    def _watch_loop(self) -> None:
        while not self.stopping.is_set():
            started = time.monotonic()
            self.tick()
            active = self.clock() - self.last_change < ACTIVE_WINDOW
            self.stopping.wait(watch_interval(active, time.monotonic() - started))

    def tick(self) -> None:
        """One watcher round: report settled external edits, refresh the workspace report if due."""
        if not os.path.isfile(os.path.join(self.runtime.root, REPO_CONFIG_DIR, REPO_CONFIG_FILE)):
            log.info("%s is no longer an Ensemble checkout: exiting", self.runtime.root)
            self.stop()
            return
        try:
            for edit in self.watcher.scan():
                self._record(edit)
        except GitError as error:
            log.warning("git status failed: %s", error)
            return
        if self.watcher.changed:
            self.last_change = self.clock()
        self._maybe_report()

    def _heard(self, body: dict[str, Any]) -> None:
        """Track hooked sessions' turns from what their hooks send: any contact means mid-turn, until idle."""
        session_id = body.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return
        with self._turns_lock:
            if body.get("status") == "idle":
                self._turns.pop(session_id, None)
            else:
                self._turns[session_id] = self.clock()

    def agent_mid_turn(self) -> str | None:
        """The hooked session most recently heard from that is mid-turn, if any."""
        now = self.clock()
        with self._turns_lock:
            self._turns = {s: t for s, t in self._turns.items() if now - t <= AGENT_TURN_WINDOW}
            return max(self._turns, key=self._turns.__getitem__) if self._turns else None

    def _record(self, edit: ExternalEdit) -> None:
        """Record an unannounced edit. While a hooked agent here is mid-turn it is that agent's doing (it ran
        a script or ``sed``), recorded on its session; otherwise it was made outside agents."""
        self.external_edits += 1
        self.last_change = self.clock()
        agent = self.agent_mid_turn()
        log.info("unannounced edit (%s): %s %s", agent or "outside agents", edit.path, edit.symbols)
        body: dict[str, Any] = {
            "path": edit.path,
            "symbols": edit.symbols,
            "tool": SHELL_EDIT_TOOL if agent else EXTERNAL_EDIT_TOOL,
            "lines_added": edit.lines_added,
            "lines_removed": edit.lines_removed,
            "imports": edit.imports,
        }
        headers = self.cfg.pref("share_signatures", True)
        if edit.signatures and headers:
            body["signatures"] = [redact(s) for s in edit.signatures]
        if edit.interface:  # a script or sed changed a function others may call
            body["interface"] = shared_interface(edit.interface, headers)
        if agent:
            self.outbox.put(lambda: self.client.record_edit(session_id=agent, **body))
        else:
            self.outbox.put(lambda: self._with_session(lambda sid: self.client.record_edit(session_id=sid, **body)))

    def _with_session(self, fn: Callable[[str], object]) -> object:
        """Run *fn* with the daemon's own session (for edits made outside agents), registering it lazily."""
        with self._session_lock:
            if self._session_id is None:
                self._session_id = self._register()
            session_id = self._session_id
        try:
            return fn(session_id)
        except ApiError as error:
            if error.status not in (403, 404):
                raise
            with self._session_lock:
                self._session_id = self._register()
                session_id = self._session_id
            return fn(session_id)

    def _register(self) -> str:
        return str(
            self.client.upsert_session(
                agent="other",
                external_id=f"{WORKSPACE_SESSION_PREFIX}{self.runtime.key}",
                cwd=self.runtime.root,
                branch=self.git.value("rev-parse", "--abbrev-ref", "HEAD"),
                head=self.git.value("rev-parse", "HEAD"),
                focus=EXTERNAL_FOCUS,
            )["id"]
        )

    def _maybe_report(self) -> None:
        now = self.clock()
        due = self.watcher.changed and now - self._computed_at >= REPORT_MIN_INTERVAL
        if not due and now - self._computed_at < REPORT_REFRESH:
            return
        self.watcher.changed = False
        self._computed_at = now
        try:
            current = working_set(self.git, self.cfg.pref("base_branch"))
        except GitError as error:
            log.warning("working set failed: %s", error)
            return
        if current.fingerprint == self._report_fingerprint and now - self._reported_at < REPORT_KEEPALIVE:
            return
        self._report_fingerprint = current.fingerprint
        self._reported_at = now
        self.outbox.put(lambda: self._report(current), key="workspace")

    def _refresh_risks(self) -> None:
        self.risks = self.client.merge_risks()

    def _report(self, current: WorkingSet) -> None:
        result = self.client.report_workspace(self.runtime.key, current.report(socket.gethostname(), self.runtime.root))
        risks = result.get("risks")
        self.risks = risks if isinstance(risks, list) else []
        log.info("workspace reported: %d files, %d merge risks", len(current.files), len(self.risks))


def status_text(live: bool, pending: int, urgent: int, high_risks: list[dict[str, Any]]) -> str:
    """One line for editors' and Claude Code's status lines."""
    if not live:
        return "ensemble: offline"
    parts: list[str] = []
    if pending:
        parts.append(f"{pending} update{'s' if pending != 1 else ''}" + (f" ({urgent} urgent)" if urgent else ""))
    if high_risks:
        first = high_risks[0]
        who = first.get("member") or "a teammate"
        more = f" +{len(high_risks) - 1}" if len(high_risks) > 1 else ""
        parts.append(f"merge risk: {first.get('path')} with {who}{more}")
    return "ensemble: " + (" · ".join(parts) if parts else "in sync")


# ---------------------------------------------------------------------- socket server


class _Handler(socketserver.BaseRequestHandler):
    server: _SocketServer

    def handle(self) -> None:
        conn: socket.socket = self.request
        conn.settimeout(2.0)
        try:
            request = protocol.decode(protocol.read_line(conn))
            reply = self.server.daemon.handle(request)
        except (OSError, ValueError) as error:
            reply = {"ok": False, "error": str(error)}
        except Exception as error:  # a bug must not take the daemon down
            log.exception("request failed")
            reply = {"ok": False, "error": f"internal error: {error}"}
        with contextlib.suppress(OSError):
            conn.sendall(protocol.encode(reply))


class _SocketServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, daemon: Daemon) -> None:
        self.daemon = daemon
        super().__init__(path, _Handler)


def configure_logging(runtime: Runtime) -> None:
    os.makedirs(os.path.dirname(runtime.log_path), exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(runtime.log_path, maxBytes=1_000_000, backupCount=2)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
