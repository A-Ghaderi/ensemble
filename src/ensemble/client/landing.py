"""The landing turn: one teammate at a time rebases, tests and pushes.

Most of the churn agents meet when they work in parallel happens when their work lands: a push
rejected because a teammate pushed first, a rebase conflict, a fix commit after the rebase showed a
break. ``ensemble land`` takes a team-wide *turn* first, so landings happen one after another, each on
top of the last.

The turn is a ref on the shared remote, ``refs/ensemble/v1/landing``, holding a parentless commit with
``landing.json`` (who, from which machine, since when, until when). Taking it is a plain push, which the
remote refuses while someone else holds it (the commits share no history, so it's never a fast
forward). Taking over a turn that expired and giving one back use ``--force-with-lease`` against the
exact commit seen, so two people can never both take it. It works with git sync and with a team server
alike: all it needs is a remote everyone pushes to.

Standard library and the ``git`` command only.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from ..daemon.gitsync import SyncError, Transport, machine_id
from ..paths import REPO_CONFIG_DIR

LOCK_REF: Final = "refs/ensemble/v1/landing"
FETCHED_REF: Final = "refs/ensemble-sync/v1/landing"
LOCK_FILE: Final = "landing.json"
DEFAULT_TTL: Final = 15 * 60.0
"""How long a turn lasts unless renewed: a landing that crashed frees the turn after this."""


@dataclass(frozen=True)
class Turn:
    member: str
    machine: str
    at: float
    expires: float
    commit: str

    def expired(self, now: float) -> bool:
        return now >= self.expires


class LandingLock:
    """The team's landing turn on *transport*'s remote, taken as *member*."""

    def __init__(self, transport: Transport, member: str, clock: Callable[[], float] = time.time) -> None:
        self.transport = transport
        self.member = member
        self.machine = machine_id()
        self.clock = clock
        self.mine: str | None = None
        """The lock commit this process holds, if any."""

    # ------------------------------------------------------------------ reading
    def holder(self) -> Turn | None:
        """Who holds the turn now (``None``: nobody)."""
        try:
            self.transport.git("fetch", "--quiet", "--no-tags", self.transport.remote, f"+{LOCK_REF}:{FETCHED_REF}")
        except SyncError:
            # no such ref on the remote: nobody is landing (forget a copy fetched earlier)
            with contextlib.suppress(SyncError):
                self.transport.git("update-ref", "-d", FETCHED_REF)
            return None
        commit = self.transport.git("rev-parse", FETCHED_REF).decode().strip()
        try:
            data = json.loads(self.transport.git("cat-file", "blob", f"{commit}:{LOCK_FILE}"))
        except (SyncError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        return Turn(
            member=str(data.get("member") or "?"),
            machine=str(data.get("machine") or ""),
            at=_number(data.get("at")),
            expires=_number(data.get("expires")),
            commit=commit,
        )

    # ------------------------------------------------------------------ taking and giving back
    def acquire(self, ttl: float = DEFAULT_TTL) -> Turn | None:
        """Take the turn. ``None`` when taken; otherwise the turn that someone else holds.

        A turn that expired, or one this machine holds as this member (a landing that crashed), is
        taken over."""
        for _ in range(3):  # the turn may be given back between our push and our look
            commit = self._lock_commit(ttl)
            try:
                self._push(commit)
            except SyncError:
                held = self.holder()
                if held is None:
                    continue
                ours = held.member == self.member and held.machine == self.machine
                if not (ours or held.expired(self.clock())):
                    return held
                try:
                    self._push(commit, lease=held.commit)
                except SyncError:
                    continue  # someone else took it over first: look again
            self.mine = commit
            return None
        held = self.holder()
        return held or Turn("?", "", 0.0, 0.0, "")

    def renew(self, ttl: float) -> bool:
        """Extend the turn this process holds; ``False`` if it was lost (taken over after expiring)."""
        if self.mine is None:
            return False
        commit = self._lock_commit(ttl)
        try:
            self._push(commit, lease=self.mine)
        except SyncError:
            return False
        self.mine = commit
        return True

    def release(self) -> None:
        """Give the turn back, if it is still ours. Never raises."""
        if self.mine is None:
            return
        with contextlib.suppress(SyncError):
            self.transport.git(
                "push",
                "--quiet",
                "--no-verify",
                f"--force-with-lease={LOCK_REF}:{self.mine}",
                self.transport.remote,
                f":{LOCK_REF}",
            )
        self.mine = None

    # ------------------------------------------------------------------ git
    def _lock_commit(self, ttl: float) -> str:
        now = self.clock()
        payload = json.dumps(
            {"member": self.member, "machine": self.machine, "at": now, "expires": now + ttl}, sort_keys=True
        ).encode()
        blob = self.transport.git("hash-object", "-w", "--stdin", data=payload).decode().strip()
        tree = self.transport.git("mktree", data=f"100644 blob {blob}\t{LOCK_FILE}\n".encode()).decode().strip()
        return (
            self.transport.git("commit-tree", "--no-gpg-sign", tree, "-m", f"Ensemble: {self.member} is landing")
            .decode()
            .strip()
        )

    def _push(self, commit: str, lease: str | None = None) -> None:
        args = ["push", "--quiet", "--no-verify"]
        if lease is not None:
            args.append(f"--force-with-lease={LOCK_REF}:{lease}")
        self.transport.git(*args, self.transport.remote, f"{commit}:{LOCK_REF}")


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- the team's landing settings

TEAM_FILE: Final = "team.json"
DEFAULT_TEST_TIMEOUT: Final = 20 * 60.0


def land_settings(root: str) -> dict[str, Any]:
    """``"land"`` in ``.ensemble/team.json`` (committed): ``{"test": "...", "timeout": seconds}``."""
    try:
        with open(os.path.join(root, REPO_CONFIG_DIR, TEAM_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    land = data.get("land") if isinstance(data, dict) else None
    return land if isinstance(land, dict) else {}


def save_land_settings(root: str, **values: Any) -> str:
    """Merge *values* into ``"land"`` in ``.ensemble/team.json`` (keeping everything else); returns the path."""
    path = os.path.join(root, REPO_CONFIG_DIR, TEAM_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    land = data.get("land")
    data["land"] = {**(land if isinstance(land, dict) else {}), **values}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    return path
