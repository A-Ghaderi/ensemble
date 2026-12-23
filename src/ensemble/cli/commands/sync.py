"""``ensemble sync``: run one round of git sync now, or show how it's going (``--status``).

Git sync is the way to coordinate without a team server: see :mod:`ensemble.daemon.gitsync`. It's turned
on with ``ensemble up --git-sync``, which commits nothing but ``.ensemble/team.json``.
"""

from __future__ import annotations

import argparse
import os
import time

from ...client import git, load_config
from ...daemon import gitsync
from ..context import CliError, project_root
from ..output import done, me, out, style
from . import Registry


def register(r: Registry) -> None:
    p = r.add("sync", sync, "share your work with teammates through git now (git sync, no server)")
    p.add_argument("--status", action="store_true", help="show the last round and each teammate seen")
    p.add_argument(
        "--key",
        action="store_true",
        help="add this machine's signing key to .ensemble/keys/NAME.pub, to commit (teammates then trust only it)",
    )
    p.add_argument(
        "--prune",
        nargs="?",
        type=float,
        const=7.0,
        metavar="DAYS",
        help="delete sync branches (ensemble/sync/*, left by cloud sessions) not updated for DAYS days (7)",
    )
    p.add_argument(
        "--trust", metavar="NAME", help="accept NAME's new signing key (they moved to another machine or reinstalled)"
    )


def run_round(root: str, remote: str, *, quiet: bool = False) -> gitsync.Report:
    """One round, reported on the terminal (``ensemble up`` runs this too)."""
    cfg = load_config(root)
    syncer = gitsync.Syncer(cfg, root, remote)
    try:
        report = syncer.round(force_publish=True)
    except gitsync.SyncError as error:
        raise CliError(str(error)) from None
    if report.published:
        done(f"Shared your work as {style.bold(cfg.member)} through {remote} ({syncer.transport.where(cfg.member)})")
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
    if a.key:
        if not cfg.member:
            raise CliError(f"this checkout isn't set up yet: `{me()} up`")
        try:
            path, changed = gitsync.publish_key(root, cfg.member)
        except gitsync.SyncError as error:
            raise CliError(str(error)) from None
        rel = os.path.relpath(path, root)
        if changed:
            done(f"Added this machine's key to {rel}")
        else:
            out(f"This machine's key is already in {rel}")
        out(
            f"  Commit {rel} and merge it the way you merge code. From then on teammates accept work under "
            f"your name only when one of the keys in it signed it."
        )
        return 0
    if a.trust:
        if not cfg.project_id:
            raise CliError(f"this checkout isn't set up yet: `{me()} up`")
        try:
            known = gitsync.trust(cfg.project_id, a.trust)
        except gitsync.SyncError as error:
            raise CliError(str(error)) from None
        if not known:
            raise CliError(f"no teammate called {a.trust!r} has synced here")
        done(f"The next snapshot on {a.trust}'s ref sets the key their work must be signed with")
    if a.prune is not None:
        if gitsync.in_cloud_session():
            raise CliError("a cloud session can't delete branches (its git proxy refuses): prune from your own machine")
        try:
            gone = gitsync.Transport(root, team["remote"]).prune(a.prune * 86400, time.time())
        except gitsync.SyncError as error:
            raise CliError(str(error)) from None
        for name in gone:
            done(f"Deleted the sync branch ensemble/sync/{name}")
        if not gone:
            out(f"No sync branch is older than {a.prune:g} days")
        return 0
    if a.status:
        if not cfg.project_id:
            raise CliError(f"this checkout isn't set up yet: `{me()} up`")
        for line in gitsync.describe(gitsync.load_state(cfg.project_id), time.time()):
            out(line)
        return 0
    report = run_round(root, team["remote"])
    return 1 if report.problems else 0
