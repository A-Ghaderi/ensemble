"""``ensemble update``: update this install the way it was installed, then restart what ran the old code.

The install method is read from where this Python lives: a uv tool (``uv-receipt.toml``), a pipx
virtualenv (``pipx_metadata.json``) or any other virtualenv (pip, as ``install.sh`` makes one). An
editable checkout is updated with ``git pull``. A system-wide install is never changed: the command is
printed instead.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib import metadata
from typing import Final

from ... import __version__
from ..context import CliError
from ..output import done, out, style
from . import Registry

DIST: Final = "ensemble-agents"
UPDATE_TIMEOUT: Final = 900.0


def register(r: Registry) -> None:
    p = r.add("update", update, "update Ensemble to the latest version (the way it was installed)")
    p.add_argument("--dry-run", action="store_true", help="print what would run, change nothing")


@dataclass(frozen=True)
class Plan:
    method: str
    """``uv``, ``pipx``, ``pip`` (a virtualenv), ``editable`` or ``system``."""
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


def requirement(source: dict[str, object], extras: list[str]) -> str:
    """The requirement that installs the latest Ensemble from where this one came from."""
    name = f"{DIST}[{','.join(extras)}]" if extras else DIST
    url = source.get("url")
    vcs = source.get("vcs_info")
    if isinstance(url, str) and isinstance(vcs, dict) and vcs.get("vcs") == "git":
        return f"{name} @ git+{url}"
    return name


def plan(prefix: str = sys.prefix, base_prefix: str = sys.base_prefix, python: str = sys.executable) -> Plan:
    source = origin()
    dir_info = source.get("dir_info")
    if isinstance(dir_info, dict) and dir_info.get("editable"):
        url = str(source.get("url", ""))
        where = url.removeprefix("file://") if url.startswith("file://") else "your checkout"
        return Plan("editable", (), f"this is a development install: run `git pull` in {where}")
    if os.path.exists(os.path.join(prefix, "uv-receipt.toml")):
        uv = shutil.which("uv") or "uv"
        return Plan("uv", ((uv, "tool", "upgrade", DIST, "--reinstall-package", DIST),))
    if os.path.exists(os.path.join(prefix, "pipx_metadata.json")):
        pipx = shutil.which("pipx") or "pipx"
        return Plan("pipx", ((pipx, "reinstall", DIST),))
    spec = requirement(source, installed_extras())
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
    if p.method == "editable":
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
            raise CliError(f"the update failed ({' '.join(command[:3])} … exited {result.returncode})")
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
