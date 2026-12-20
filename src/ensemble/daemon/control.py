"""Starting, finding and stopping a checkout's daemon (used by hooks and ``ensemble daemon``)."""

from __future__ import annotations

import os
import sys
import time
from typing import Final

from .. import compat
from ..client import Config
from . import protocol
from .runtime import SUPPORTED, Runtime

START_WAIT: Final = 3.0
RESTART_WAIT: Final = 3.0
"""How long a session start waits for a daemon left over from before an update to exit."""
STOP_WAIT: Final = 6.0  # a stopping daemon may spend up to 3 s flushing its outbox before it lets go


def disabled(cfg: Config) -> bool:
    """Auto-start is off with ``ENSEMBLE_DAEMON=off`` (tests, CI) or the ``daemon: false`` preference."""
    if os.environ.get("ENSEMBLE_DAEMON", "").lower() in ("0", "off", "false", "no"):
        return True
    return cfg.pref("daemon", True) is False


def ask(
    runtime: Runtime, request: protocol.Message, timeout: float = protocol.DEFAULT_TIMEOUT
) -> protocol.Message | None:
    if not SUPPORTED:
        return None
    return protocol.ask(runtime.socket_path, request, timeout)


def running(runtime: Runtime) -> protocol.Message | None:
    """The daemon's ``hello`` reply, or ``None`` when none answers."""
    reply = ask(runtime, {"op": "hello"})
    return reply if reply and reply.get("ok") else None


def spawn(runtime: Runtime) -> bool:
    """Start a detached daemon for the checkout; returns at once (``False`` if it can't be started).

    Racing starts are harmless: the second daemon fails to take the lock and exits.
    """
    if not SUPPORTED:
        return False
    import subprocess  # noqa: PLC0415 (only when spawning: hooks' hot path never needs it)

    env = {**os.environ, "ENSEMBLE_DAEMON_CHILD": "1"}
    try:
        subprocess.Popen(
            [sys.executable, "-m", "ensemble", "daemon", "run", "--root", runtime.root],
            cwd=runtime.root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False
    return True


def ensure(runtime: Runtime, wait: float = 0.0) -> protocol.Message | None:
    """Make sure a daemon runs; with *wait*, block up to that long for it to answer."""
    hello = running(runtime)
    if hello and hello.get("build") != compat.build():  # started before `ensemble update`: old code
        stop(runtime, wait=RESTART_WAIT)
        hello = None
    if hello or not spawn(runtime):
        return hello
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.05)
        hello = running(runtime)
        if hello:
            return hello
    return None


def stop(runtime: Runtime, wait: float = STOP_WAIT) -> bool:
    """Ask the daemon to exit; ``True`` once it is gone: socket removed *and* checkout lock released.

    The socket goes first (clients stop using it at once), but the lock is held until the outbox is
    flushed. Waiting for the lock is what lets ``restart`` start a successor straight away.
    """
    if ask(runtime, {"op": "stop"}) is None and not _locked(runtime):
        return True
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not os.path.exists(runtime.socket_path) and not _locked(runtime):
            return True
        time.sleep(0.05)
    return False


def _locked(runtime: Runtime) -> bool:
    """Whether a daemon holds this checkout's lock (probed without blocking, released at once)."""
    import fcntl  # noqa: PLC0415 (Unix only, like the daemon)

    try:
        fd = os.open(runtime.lock_path, os.O_RDONLY)
    except OSError:
        return False  # never started here
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)  # closing releases our probe lock
    return False
