"""Builds the ``ensemble`` argument parser and runs one command, turning expected failures into exit codes.

Exit codes: ``0`` success, ``1`` a check failed (``check``, ``doctor``), ``2`` a user-facing error,
``130`` interrupted.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from .. import __version__
from ..client import ApiError, Unreachable
from ..integrations.claude_code.installer import SettingsFileError
from .commands import (
    Handler,
    Registry,
    access,
    coordinate,
    deploy,
    internal,
    live,
    plan,
    quickstart,
    server,
    setup,
    team,
)
from .context import CliError
from .output import err

EXIT_ERROR = 2
EXIT_INTERRUPTED = 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ensemble", description="Shared coordination for coding agents.")
    parser.add_argument("--version", action="version", version=f"ensemble {__version__}")
    subcommands = parser.add_subparsers(dest="command", metavar="<command>", required=True)
    json_flag = argparse.ArgumentParser(add_help=False)
    json_flag.add_argument("--json", action="store_true", help="machine-readable output")
    registry = Registry(subcommands, json_flag)
    for module in (quickstart, deploy, server, setup, team, coordinate, plan, access, live, internal):
        module.register(registry)
    return parser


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
