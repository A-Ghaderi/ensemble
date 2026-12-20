"""``ensemble sync``: run one round of git sync now, or show how it's going (``--status``).

Git sync is the way to coordinate without a team server: see :mod:`ensemble.daemon.gitsync`. It's turned
on with ``ensemble up --git-sync``, which commits nothing but ``.ensemble/team.json``.
"""

from __future__ import annotations

import argparse
import time

from ...client import git, load_config
from ...daemon import gitsync
from ..context import CliError, project_root
from ..output import done, me, out, style
from . import Registry


def register(r: Registry) -> None:
    p = r.add("sync", sync, "share your work with teammates through git now (git sync, no server)")
    p.add_argument("--status", action="store_true", help="show the last round and each teammate seen")


def run_round(root: str, remote: str, *, quiet: bool = False) -> gitsync.Report:
    """One round, reported on the terminal (``ensemble up`` runs this too)."""
    cfg = load_config(root)
    try:
        report = gitsync.Syncer(cfg, root, remote).round(force_publish=True)
    except gitsync.SyncError as error:
        raise CliError(str(error)) from None
    if report.published:
        done(f"Shared your work as {style.bold(cfg.member)} through {remote} ({gitsync.REF_PREFIX}{cfg.member})")
    for name, what in report.teammates.items():
        mark = style.red("✗") if what.startswith("failed") else style.green("✓")
        out(f"{mark} {name}: {what}")
    for problem in report.problems:
        out(style.yellow(f"! {problem}"))
    if not report.teammates and not quiet:
        out(style.dim("  No teammates have synced yet: they pull, then run `ensemble up` in their clone."))
    return report


def sync(a: argparse.Namespace) -> int:
    root = project_root(git.toplevel(".") or ".")
    team = gitsync.team_settings(root)
    if team is None:
        raise CliError(f"git sync is off in this repo; turn it on with `{me()} up --git-sync`")
    cfg = load_config(root)
    if a.status:
        if not cfg.project_id:
            raise CliError(f"this checkout isn't set up yet: `{me()} up`")
        for line in gitsync.describe(gitsync.load_state(cfg.project_id), time.time()):
            out(line)
        return 0
    report = run_round(root, team["remote"])
    return 1 if report.problems else 0
