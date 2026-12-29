"""``ensemble update``: update this install the way it was installed, then restart what ran the old code.

The install method is read from where this Python lives: a uv tool (``uv-receipt.toml``), a pipx
virtualenv (``pipx_metadata.json``) or any other virtualenv (pip, as ``install.sh`` makes one). An
editable checkout is updated with ``git pull``. A system-wide install is never changed: the command is
printed instead.

An install from git moves to the newest release (the highest ``vX.Y.Z`` tag), not to whatever is on the
main branch. One made from a named branch (``…@dev``) keeps following that branch.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib import metadata
from typing import Final

from ... import __version__, compat
from ..context import CliError
from ..output import done, out, style
from . import Registry

DIST: Final = "ensemble-agents"
UPDATE_TIMEOUT: Final = 900.0
RELEASE_TAG: Final = re.compile(r"v\d+\.\d+\.\d+")
COMMIT: Final = re.compile(r"[0-9a-f]{7,40}")


def register(r: Registry) -> None:
    p = r.add("update", update, "update Ensemble to the latest version (the way it was installed)")
    p.add_argument("--dry-run", action="store_true", help="print what would run, change nothing")


@dataclass(frozen=True)
class Plan:
    method: str
    """``uv``, ``pipx``, ``pip`` (a virtualenv), ``editable``, ``newer`` or ``system``."""
    commands: tuple[tuple[str, ...], ...]
    note: str = ""


def origin() -> dict[str, object]:
    """Where this install came from (PEP 610 ``direct_url.json``); empty for an index such as PyPI."""
    try:
        raw = metadata.distribution(DIST).read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        return {}
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def installed_extras() -> list[str]:
    """The extras whose requirements are all installed (pip records no extras, so they are inferred)."""
    try:
        requires = metadata.distribution(DIST).requires or []
    except metadata.PackageNotFoundError:
        return []
    needs: dict[str, list[str]] = {}
    for req in requires:
        name, _, marker = req.partition(";")
        if "extra ==" not in marker:
            continue
        extra = marker.split("extra ==", 1)[1].strip().strip("'\"")
        dist = name.strip().split("[")[0]
        for sep in "<>=!~ (":
            dist = dist.split(sep)[0]
        needs.setdefault(extra, []).append(dist)
    present: list[str] = []
    for extra, dists in sorted(needs.items()):
        if extra in ("all", "dev"):
            continue
        try:
            for dist in dists:
                metadata.distribution(dist)
        except metadata.PackageNotFoundError:
            continue
        present.append(extra)
    return present


def git_url(source: dict[str, object]) -> str | None:
    """The git repository this install came from; None when it came from elsewhere."""
    url, vcs = source.get("url"), source.get("vcs_info")
    return url if isinstance(url, str) and isinstance(vcs, dict) and vcs.get("vcs") == "git" else None


def followed_branch(source: dict[str, object]) -> str | None:
    """The branch the user asked for by name (``…@dev``); None for a release, a commit or no choice."""
    vcs = source.get("vcs_info")
    asked = vcs.get("requested_revision") if isinstance(vcs, dict) else None
    if not isinstance(asked, str) or not asked or RELEASE_TAG.fullmatch(asked) or COMMIT.fullmatch(asked):
        return None
    return asked


def latest_release(url: str) -> str | None:
    """The highest ``vX.Y.Z`` tag at *url*; None when it has none (a fork without tags)."""
    try:
        result = subprocess.run(
            ["git", "ls-remote", "--tags", "--refs", url, "v*"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise CliError(f"could not read the latest release from {url}: {e}") from None
    if result.returncode != 0:
        why = (result.stderr.strip().splitlines() or ["git failed"])[-1]
        raise CliError(f"could not read the latest release from {url}: {why}")
    names = [line.rpartition("refs/tags/")[2] for line in result.stdout.splitlines()]
    return max((n for n in names if RELEASE_TAG.fullmatch(n)), key=compat.parse, default=None)


def requirement(source: dict[str, object], extras: list[str], revision: str | None = None) -> str:
    """The requirement that installs Ensemble, at *revision*, from where this one came from."""
    name = f"{DIST}[{','.join(extras)}]" if extras else DIST
    url = git_url(source)
    if url is None:
        return name
    return f"{name} @ git+{url}@{revision}" if revision else f"{name} @ git+{url}"


def plan(prefix: str = sys.prefix, base_prefix: str = sys.base_prefix, python: str = sys.executable) -> Plan:
    source = origin()
    dir_info = source.get("dir_info")
    if isinstance(dir_info, dict) and dir_info.get("editable"):
        url = str(source.get("url", ""))
        where = url.removeprefix("file://") if url.startswith("file://") else "your checkout"
        return Plan("editable", (), f"this is a development install: run `git pull` in {where}")
    repo = git_url(source)
    revision = None
    if repo is not None:
        branch = followed_branch(source)
        revision = branch or latest_release(repo)
        if not branch and revision and compat.older(revision, __version__):
            return Plan("newer", (), f"Ensemble {__version__} is newer than the latest release ({revision})")
    spec = requirement(source, installed_extras(), revision)
    # uv and pipx remember the revision they were given, so their own upgrade commands would stay on it
    if os.path.exists(os.path.join(prefix, "uv-receipt.toml")):
        uv = shutil.which("uv") or "uv"
        if repo is not None:
            return Plan("uv", ((uv, "tool", "install", "--force", "--reinstall-package", DIST, spec),))
        return Plan("uv", ((uv, "tool", "upgrade", DIST, "--reinstall-package", DIST),))
    if os.path.exists(os.path.join(prefix, "pipx_metadata.json")):
        pipx = shutil.which("pipx") or "pipx"
        if repo is not None:
            # as `pipx reinstall` does. `install --force` refuses to change an install whose Python is in a
            # group-writable folder, as python.org's is on a Mac (pipx 1.22)
            return Plan("pipx", ((pipx, "uninstall", DIST), (pipx, "install", spec)))
        return Plan("pipx", ((pipx, "reinstall", DIST),))
    pip = (python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check")
    commands = ((*pip, "--upgrade", "--force-reinstall", "--no-deps", spec), (*pip, spec))
    if prefix != base_prefix:  # a virtualenv of its own (install.sh makes one)
        return Plan("pip", commands)
    return Plan("system", commands, "Ensemble is installed into a system Python; update it yourself with:")


def installed_commit(python: str = sys.executable) -> str:
    """The commit the install now on disk came from (a fresh interpreter: this one has the old code)."""
    code = (
        "import json\nfrom importlib import metadata as m\n"
        f"d = m.distribution({DIST!r})\n"
        "u = json.loads(d.read_text('direct_url.json') or '{}')\n"
        "print(d.version, (u.get('vcs_info') or {}).get('commit_id', '')[:7])"
    )
    try:
        result = subprocess.run(
            [python, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return " ".join(result.stdout.split()) if result.returncode == 0 else ""


def describe(version_and_commit: str) -> str:
    version, _, commit = version_and_commit.partition(" ")
    return f"{version} ({commit})" if commit else version


def update(a: argparse.Namespace) -> int:
    p = plan()
    if p.method in ("editable", "newer"):
        out(p.note)
        return 0
    if p.method == "system" or a.dry_run:
        if p.note:
            out(p.note)
        for command in p.commands:
            out("  " + style.cyan(" ".join(_quote(c) for c in command)))
        return 0
    before = installed_commit() or __version__
    out(f"Updating Ensemble ({p.method}) …")
    sys.stdout.flush()  # before the installer's own output
    for command in p.commands:
        try:
            result = subprocess.run(command, timeout=UPDATE_TIMEOUT, check=False)
        except FileNotFoundError:
            raise CliError(f"`{command[0]}` is not on PATH; run this yourself: {' '.join(command)}") from None
        except subprocess.TimeoutExpired:
            raise CliError("the update took too long and was stopped; run `ensemble update` again") from None
        if result.returncode != 0:
            again = " ".join(_quote(c) for c in command)
            raise CliError(f"the update failed (exit code {result.returncode}); to try again, run: {again}")
    after = installed_commit() or "?"
    if after == before:
        done(f"Ensemble is up to date: {describe(after)}")
    else:
        done(f"Updated Ensemble: {describe(before)} → {describe(after)}")
    _restart_local_server()
    out(
        style.dim(
            "  Agent sessions you start from now on use the new version (running ones switch at their next start)."
        )
    )
    return 0


def _restart_local_server() -> None:
    from .quickstart import healthy, local_server_url, restart_local_server  # noqa: PLC0415

    url = local_server_url()
    if url and healthy(url):
        port = int(url.rsplit(":", 1)[1])
        restart_local_server(port)
        done(f"Restarted the local server ({url}) on the new version")


def _quote(arg: str) -> str:
    return f'"{arg}"' if any(c in arg for c in " []@") else arg
