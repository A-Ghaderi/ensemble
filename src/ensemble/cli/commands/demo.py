"""``ensemble demo``: see Ensemble work in a minute, with a pretend teammate on this machine's server.

Ensemble only speaks up when someone else's work is near yours, so a newcomer working alone sees nothing.
The demo adds ``demo-teammate`` to the project: its agent declares that it is reworking a real function
of this repository and has just edited it. The demo then shows the warning your agent would get before
editing that function, and how to see it in your agent. ``--stop`` takes the pretend work away.

It runs only on the server ``ensemble up`` started on this machine: on a team server, every teammate
would see the pretend teammate too.
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from typing import Any, Final

from ...client import ApiError, Client, git, load_config
from ...codeintel.symbols import definitions
from ...paths import suffix
from ..context import CliError, project_root
from ..output import done, me, out, style
from . import Registry
from . import quickstart as qs

TEAMMATE: Final = "demo-teammate"
SESSION: Final = "ensemble-demo"
CODE_SUFFIXES: Final = frozenset(
    [
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".rb",
        ".cs",
        ".php",
        ".swift",
        ".scala",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
    ]
)
MAX_FILE_BYTES: Final = 300_000
MAX_CANDIDATES: Final = 300
STATE_FILE: Final = "demo.json"


def register(r: Registry) -> None:
    p = r.add("demo", demo, "see Ensemble warn your agent, with a pretend teammate (on this machine only)")
    p.add_argument("--stop", action="store_true", help="take the pretend teammate's work away")
    p.add_argument("--file", metavar="PATH", help="the file the pretend teammate works on (default: picked for you)")


@dataclass(frozen=True)
class Target:
    path: str
    symbol: str
    """A function or class in *path*; empty when no code file has one (the warning is about the file)."""


# --------------------------------------------------------------------------- picking what to "work on"


def _candidates(root: str) -> list[str]:
    """Code files, recently changed ones first (what a teammate would plausibly touch), tests last."""
    recent = (git.run("log", "-n", "200", "--name-only", "--format=", cwd=root) or "").splitlines()
    tracked = (git.run("ls-files", cwd=root) or "").splitlines()
    seen: dict[str, None] = {}
    for raw in [*recent, *tracked]:
        path = raw.strip()
        if path and suffix(path) in CODE_SUFFIXES and os.path.isfile(os.path.join(root, path)):
            seen.setdefault(path, None)
    paths = list(seen)
    return sorted(paths, key=lambda p: "test" in p.lower())[:MAX_CANDIDATES]


def pick_target(root: str, wanted: str | None = None) -> Target:
    paths = [wanted] if wanted else _candidates(root)
    for path in paths:
        full = os.path.join(root, path)
        try:
            if os.path.getsize(full) > MAX_FILE_BYTES:
                continue
            with open(full, encoding="utf-8") as f:
                source = f.read()
        except (OSError, UnicodeDecodeError):
            if wanted:
                raise CliError(f"can't read {wanted}") from None
            continue
        defs = [
            d for d in definitions(source, path) if d.end - d.start >= 2 and not d.name.split(".")[-1].startswith("_")
        ]
        functions = [d for d in defs if "." not in d.name] or defs
        if functions:
            return Target(path, functions[0].name)
        if wanted:
            return Target(path, "")
    if wanted:
        raise CliError(f"no such file: {wanted}")
    tracked = (git.run("ls-files", cwd=root) or "").splitlines()
    if not tracked:
        raise CliError("this repository has no committed files yet: commit something, then run the demo")
    readme = next((p for p in tracked if p.lower().startswith("readme")), tracked[0])
    return Target(readme, "")


# --------------------------------------------------------------------------- the pretend teammate


def _state() -> dict[str, Any]:
    return qs._read_json(qs._path(STATE_FILE))


def _save_state(data: dict[str, Any]) -> None:
    qs._write_private(qs._path(STATE_FILE), json.dumps(data, indent=2) + "\n")


def _join_code(server: str, project_id: str) -> str:
    code = (qs._read_json(qs._path("projects.json")).get(project_id) or {}).get("join_code")
    if isinstance(code, str) and code:
        return code
    # not remembered (made before `up` kept it): a new one, kept from now on
    fresh = Client(server).request(
        "POST", f"/api/v1/admin/projects/{project_id}/join-code", {}, token=qs.local_admin_token()
    )
    code = str(fresh["join_code"])
    qs._remember_join(project_id, server, code)
    return code


def teammate(server: str, project_id: str) -> Client:
    """The pretend teammate's client: joined once, its token kept on this machine (mode 0600)."""
    state = _state()
    known = state.get(project_id) or {}
    if known.get("token"):
        client = Client(server, project_id, known["token"])
        try:
            client.me()
            return client
        except ApiError as error:
            if error.status not in (401, 403, 404):
                raise
    code = _join_code(server, project_id)
    for attempt in range(1, 10):
        name = TEAMMATE if attempt == 1 else f"{TEAMMATE}-{attempt}"
        try:
            joined = Client(server).join(project_id, code, name)
        except ApiError as error:
            if error.status == 409:  # taken (an earlier demo whose token was lost): next name
                continue
            raise
        state[project_id] = {"token": joined["token"], "name": name}
        _save_state(state)
        return Client(server, project_id, joined["token"])
    raise CliError("could not add the pretend teammate (every demo name is taken)")


def start(client: Client, target: Target) -> str:
    """The pretend teammate starts working on *target*; returns its name."""
    name = str(client.me()["member"]["name"])
    what = f"{target.symbol}() in {target.path}" if target.symbol else target.path
    session = client.upsert_session(
        external_id=SESSION, agent="claude-code", branch=f"demo/{name}", focus=f"Reworking error handling of {what}"
    )["id"]
    intents = [i for i in client.list_intents(status="active") if i.get("member_name") == name]
    if not any(i.get("title", "").endswith(what) for i in intents):
        client.declare_intent(
            session_id=session,
            title=f"Rework error handling of {what}",
            description="(Ensemble demo: a pretend teammate. `ensemble demo --stop` removes this.)",
            scope=[target.path],
            symbols=[target.symbol] if target.symbol else [],
        )
    client.record_edit(
        session_id=session,
        path=target.path,
        symbols=[target.symbol] if target.symbol else [],
        tool="Edit",
        lines_added=14,
        lines_removed=5,
    )
    return name


def stop(client: Client) -> int:
    """Take the pretend teammate's work away (its name stays, ready for the next demo)."""
    name = str(client.me()["member"]["name"])
    finished = 0
    for intent in client.list_intents(status="active"):
        if intent.get("member_name") == name:
            client.update_intent(intent["id"], status="abandoned")
            finished += 1
    session = client.upsert_session(external_id=SESSION, agent="claude-code")["id"]
    client.release(session_id=session)
    client.end_session(session)
    return finished


# --------------------------------------------------------------------------- the command


def demo(a: argparse.Namespace) -> int:
    root = project_root(git.toplevel(os.getcwd()) or os.getcwd())
    cfg = load_config(root)
    if not cfg.complete:
        raise CliError(f"set this repo up first: `{me()} up`, then `{me()} demo`")
    if not qs.is_managed(cfg.project_id, cfg.server):
        raise CliError(
            "the demo adds a pretend teammate, so it runs only on the server `ensemble up` started on this "
            "machine (on a team server, everyone would see it). Try it in another repo: `ensemble up`, then "
            "`ensemble demo`."
        )
    if not qs.healthy(cfg.server):
        raise CliError(f"the local server isn't running: `{me()} up` starts it again")
    other = teammate(cfg.server, cfg.project_id)
    if a.stop:
        stop(other)
        done("The pretend teammate stopped working; its intent is abandoned and its claims released")
        return 0

    target = pick_target(root, a.file)
    name = start(other, target)
    what = f"`{target.symbol}` in {target.path}" if target.symbol else target.path
    done(f"Added a pretend teammate, {style.bold(name)}: its agent is reworking {what} and just edited it")

    mine = Client.from_config(cfg)
    seen = mine.check(target.path, [target.symbol] if target.symbol else [], notify=False)
    out()
    out(style.bold(f"What your agent is told before it edits {what}:"))
    text = str(seen.get("context") or "").strip() or f"({seen.get('decision', 'allow')}: nothing to say)"
    for line in text.splitlines():
        out("  " + style.dim("│ ") + line)
    out()
    ask = f"add input validation to {target.symbol} in {target.path}" if target.symbol else f"tidy up {target.path}"
    cli = me()
    out(style.bold("See it in your agent:"))
    out(f"  Start Claude Code (or Codex) here and ask: {style.cyan(repr(ask))}")
    out(f"  Before editing, it hears that {name} is changing the same code and can coordinate first.")
    out()
    status, stop_it = style.cyan(cli + " status"), style.cyan(cli + " demo --stop")
    out(f"  {status} shows the pretend teammate; {stop_it} removes its work.")
    return 0
