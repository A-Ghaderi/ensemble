"""``ensemble run -- <agent command>``: coordination for agents without hooks (Aider, or anything else).

While the command runs it has an Ensemble session, kept mid-turn through the checkout's daemon. The
daemon's watcher records every file change in the checkout as that session's edits (tool ``shell``),
with symbols and signatures, so teammates see the work, file checks warn them, and the server infers an
intent for the judge. The session ends when the command exits. What such an agent can't get is a pre-edit
check or team updates in its context: it learns those only through MCP, if it speaks MCP.
"""

from __future__ import annotations

import contextlib
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Sequence
from typing import Final

from ...client import git
from ...client.api import Client
from ...client.config import Config
from ...domain import AGENTS, Agent
from ...redact import shared_focus
from ..claude_code import local

BEAT_SECONDS: Final = 60.0
"""Well inside the daemon's mid-turn window (10 minutes)."""
SETTLE_SECONDS: Final = 5.0
"""After the command exits: long enough for the watcher (2 s debounce) to see its last changes."""
MESSAGE_FLAGS: Final = ("--message", "-m", "--msg")
"""Aider's one-shot prompt flags: the closest thing to a prompt such a command line has."""


def agent_of(argv: Sequence[str]) -> Agent:
    name = argv[0].rsplit("/", 1)[-1] if argv else ""
    for known in AGENTS:
        if name == known:
            return known
    return "other"


def focus_of(argv: Sequence[str]) -> str | None:
    for i, arg in enumerate(argv[:-1]):
        if arg in MESSAGE_FLAGS:
            return argv[i + 1]
    return None


def run(
    cfg: Config,
    argv: Sequence[str],
    *,
    agent: Agent | None = None,
    focus: str | None = None,
    client: Client | None = None,
    beat: float = BEAT_SECONDS,
    settle: float = SETTLE_SECONDS,
) -> int:
    """Run *argv* as an agent session; its exit code."""
    root = cfg.root or "."
    client = client or Client.from_config(cfg)
    local.ensure_running(cfg)
    session_id = str(
        client.upsert_session(
            agent=agent or agent_of(argv),
            cwd=root,
            branch=git.branch(root),
            head=git.head(root),
            external_id=f"run-{uuid.uuid4().hex[:12]}",
        )["id"]
    )
    text = focus or focus_of(argv)
    client.heartbeat(
        session_id, status="active", focus=shared_focus(text, cfg.pref("share_prompts", "task")) if text else None
    )
    stop = threading.Event()

    def keep_mid_turn() -> None:
        while True:
            local.send(cfg, "heartbeat", {"session_id": session_id, "status": "active"})
            if stop.wait(beat):
                return

    beater = threading.Thread(target=keep_mid_turn, name="ensemble-run", daemon=True)
    beater.start()
    proc = subprocess.Popen(list(argv))
    try:
        while True:
            try:
                return proc.wait()
            except KeyboardInterrupt:  # the agent handles ^C itself; wait for it to finish
                if sys.platform != "win32":  # Windows already gave the console's ^C to the agent too
                    with contextlib.suppress(ProcessLookupError):
                        proc.send_signal(signal.SIGINT)
    finally:
        if local.runtime(cfg) is not None:
            time.sleep(settle)  # its last changes are still this session's
        stop.set()
        beater.join(timeout=2)
        local.send(cfg, "heartbeat", {"session_id": session_id, "status": "idle"})
        with contextlib.suppress(Exception):
            client.end_session(session_id)
