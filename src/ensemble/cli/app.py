"""Builds the ``ensemble`` argument parser and runs one command, turning expected failures into exit codes.

Exit codes: ``0`` success, ``1`` a check failed (``check``, ``doctor``), ``2`` a user-facing error,
``130`` interrupted.
"""

from __future__ import annotations

import argparse
import textwrap
from collections.abc import Sequence
from typing import Final

from .. import __version__
from ..client import ApiError, Unreachable
from ..integrations.claude_code.installer import SettingsFileError
from .commands import (
    Handler,
    Registry,
    Subcommands,
    access,
    coordinate,
    demo,
    deploy,
    internal,
    land,
    live,
    noise,
    people,
    plan,
    privacy,
    quickstart,
    report,
    server,
    setup,
    sync,
    team,
    update,
)
from .context import CliError
from .output import err, out

EXIT_ERROR = 2
EXIT_INTERRUPTED = 130


OVERVIEW: Final = (
    ("Start", (("up", "set this repo up, or repair it (one command, safe to re-run)"),
               ("demo", "see it warn your agent, with a pretend teammate"),
               ("join", "join a teammate's project with the line they sent you"),
               ("login", "join with your GitHub account instead"))),
    ("Every day", (("status", "who is working on what, right now"),
                   ("plan", "split a task into parts for several people or agents"),
                   ("msg", "message a teammate (or 'all')"),
                   ("dashboard", "open the live dashboard"))),
    ("When something is off", (("doctor", "check the setup and say how to fix it"),)),
)  # fmt: skip
"""What ``ensemble`` and ``ensemble --help`` show: the few commands a newcomer needs."""

GROUPS: Final = (
    ("Get started", ("up", "demo", "join", "login", "install", "repo")),
    ("Every day", ("status", "plan", "msg", "inbox", "dashboard", "who", "conflicts", "feedback", "mute", "unmute",
                   "sync", "land", "digest", "report")),
    ("People in the loop", ("approvals", "approve", "panel")),
    ("Coordinating by hand (agents do this themselves)",
     ("intent", "intent-done", "intents", "claim", "release", "check", "decide", "decisions")),
    ("Team admin", ("settings", "alerts", "join-code", "revoke", "token")),
    ("Running a server", ("serve", "deploy", "down", "init")),
    ("Your data", ("privacy", "export", "forget")),
    ("Other", ("doctor", "update", "run", "uninstall", "statusline", "help")),
    ("Run by agents and hooks, not by hand", ("hook", "mcp", "daemon")),
)  # fmt: skip
"""``ensemble help --all``: every command, grouped (a test checks none is missing)."""


def overview() -> str:
    lines = ["Ensemble: your team's coding agents see each other's work.", ""]
    for title, commands in OVERVIEW:
        lines.append(f"{title}:")
        lines += [f"  {name:<11}{text}" for name, text in commands]
        lines.append("")
    lines.append("All commands: ensemble help --all     One command: ensemble <command> --help")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ensemble",
        usage="ensemble <command> [options]",
        description=overview(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"ensemble {__version__}")
    subcommands = parser.add_subparsers(dest="command", metavar="<command>", help=argparse.SUPPRESS)
    json_flag = argparse.ArgumentParser(add_help=False)
    json_flag.add_argument("--json", action="store_true", help="machine-readable output")
    registry = Registry(subcommands, json_flag)
    for module in (
        quickstart,
        demo,
        deploy,
        server,
        setup,
        team,
        coordinate,
        noise,
        plan,
        privacy,
        access,
        live,
        internal,
        update,
        sync,
        land,
        people,
        report,
    ):
        module.register(registry)
    p = registry.add("help", lambda a: _help(subcommands, a), "list commands, or explain one")
    p.add_argument("topic", nargs="?", metavar="COMMAND", help="a command to explain")
    p.add_argument("--all", action="store_true", help="every command, grouped")
    parser.set_defaults(handler=lambda a: _help(subcommands, argparse.Namespace(topic=None, all=False)))
    return parser


def _help(subcommands: Subcommands, a: argparse.Namespace) -> int:
    commands: dict[str, argparse.ArgumentParser] = dict(subcommands.choices)
    if a.topic:
        if a.topic not in commands:
            raise CliError(f"no command {a.topic!r}; see: ensemble help --all")
        commands[a.topic].print_help()
        return 0
    if not a.all:
        out(overview())
        return 0
    for title, names in GROUPS:
        out(f"{title}:")
        for name in names:
            text = textwrap.fill(commands[name].description or "", width=96, subsequent_indent=" " * 14)
            out(f"  {name:<12}{text}")
        out()
    out("One command in detail: ensemble <command> --help")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Handler = args.handler
    try:
        return handler(args)
    except Unreachable as e:
        err(f"ensemble: {e.detail}\n  run `ensemble doctor` for the fix (after a reboot: `ensemble up`)")
    except ApiError as e:
        err(f"ensemble: server error {e.status}: {e.detail}")
    except (CliError, SettingsFileError) as e:
        err(f"ensemble: {e}")
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    return EXIT_ERROR
