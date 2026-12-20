"""Live mode: ``daemon`` (the per-checkout background process), ``statusline`` and ``conflicts``."""

from __future__ import annotations

import argparse
import os
from typing import Any

from ...client import load_config
from ...daemon import control
from ...daemon.runtime import SUPPORTED, Runtime
from ..context import CliError, require_project
from ..output import BAD, OK, dump_json, out, severity, style
from . import Registry

START_WAIT = 3.0


def register(r: Registry) -> None:
    p = r.add("daemon", daemon, "the background process that keeps this checkout live", json=True)
    p.add_argument("action", choices=("start", "stop", "status", "run", "restart"))
    p.add_argument("--root", help=argparse.SUPPRESS)  # set by `spawn`: the checkout to serve
    r.add("statusline", statusline, "one line of team status (for Claude Code's or a shell's status line)")
    r.add("conflicts", conflicts, "predicted merge conflicts with teammates' unmerged work", json=True)


def _runtime(root: str | None = None) -> tuple[Any, Runtime]:
    if not SUPPORTED:
        raise CliError("the daemon needs Unix sockets; on Windows hooks talk to the server directly")
    project = require_project() if root is None else None
    cfg = project.cfg if project else load_config(root)
    if not cfg.complete or not cfg.root:
        raise CliError("no Ensemble project configured here; run `ensemble join` (or `ensemble init`) first")
    return cfg, Runtime.for_root(cfg.root)


def daemon(a: argparse.Namespace) -> int:
    if a.action == "run":
        return _run(a.root)
    _, runtime = _runtime()
    if a.action in ("stop", "restart"):
        stopped = control.stop(runtime)
        if a.action == "stop":
            out(f"{OK} daemon stopped" if stopped else f"{BAD} daemon did not stop")
            return 0 if stopped else 1
    if a.action in ("start", "restart"):
        hello = control.ensure(runtime, wait=START_WAIT)
        if not hello:
            out(f"{BAD} daemon did not start; see {runtime.log_path}")
            return 1
        out(f"{OK} daemon running (pid {hello.get('pid')}) for {runtime.root}")
        return 0
    reply = control.ask(runtime, {"op": "status"})
    if a.json:
        dump_json(reply or {"running": False})
        return 0 if reply else 1
    if not reply:
        out(f"- no daemon running for {runtime.root}")
        out("  (normal until the first Claude Code session starts it; or run `ensemble daemon start`)")
        return 1
    out(f"{OK} daemon running for {runtime.root}  (uptime {reply.get('uptime')}s)")
    out(f"  inbox:  {'live' if reply.get('inbox_live') else 'offline'}, {reply.get('pending')} pending")
    out(f"  merges: {reply.get('risks')} predicted risk(s), {reply.get('high_risks')} high")
    out(f"  edits outside agents: {reply.get('external_edits')}, outbox: {reply.get('outbox')}")
    out(f"  log: {runtime.log_path}")
    return 0


def _run(root: str | None) -> int:
    from ...daemon.server import AlreadyRunning, Daemon, configure_logging  # noqa: PLC0415 (daemon process only)

    cfg, runtime = _runtime(os.path.abspath(root) if root else None)
    configure_logging(runtime)
    instance = Daemon(cfg, runtime)
    try:
        instance.acquire()
    except AlreadyRunning:
        return 0
    instance.run()
    return 0


def statusline(_: argparse.Namespace) -> int:
    """Never fails and never blocks: a status line runs constantly (Claude Code's stdin payload is unused)."""
    cfg = load_config(os.getcwd())
    if not cfg.complete or not cfg.root or not SUPPORTED:
        return 0
    reply = control.ask(Runtime.for_root(cfg.root), {"op": "status"}, timeout=0.3)
    out(str(reply["text"]) if reply and reply.get("ok") else "ensemble: no daemon")
    return 0


def conflicts(a: argparse.Namespace) -> int:
    project = require_project()
    risks = project.client.merge_risks()
    if a.json:
        dump_json(risks)
        return 0
    if not risks:
        out(f"{OK} no predicted merge conflicts with teammates' unmerged work")
        return 0
    for risk in risks:
        tag = severity(str(risk.get("severity")))
        out(f"{tag} {style.bold(str(risk.get('path')))}  ({risk.get('confidence')})")
        out(f"    {risk.get('message')}")
    return 1 if any(r.get("severity") in ("high", "block") for r in risks) else 0
