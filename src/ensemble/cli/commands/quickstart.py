"""``ensemble up`` / ``ensemble down``: from a plain git repo to a coordinated one in one command.

``up`` is idempotent. In a repo that is not on Ensemble yet it creates a project (on a server it starts
on this machine, unless ``--server`` names a team server), installs the Claude Code hooks and prints
the line teammates run. In a repo that already is, it makes sure the local server is running and the
hooks are installed, and prints the same summary.

The local server is for agents and clones on this machine. It listens on localhost only and keeps its
database, admin token and log under ``$XDG_DATA_HOME/ensemble`` (``~/.local/share/ensemble``). For
teammates on other machines, run ``ensemble serve`` somewhere they can reach (docs/DEPLOYMENT.md).
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse

from ... import compat
from ...client import ApiError, Client, Unreachable, git, load_config
from ...daemon import gitsync
from ...domain import POLICIES
from ...integrations.agents import installer as agent_installer
from ...integrations.claude_code import installer
from ...paths import REPO_CONFIG_DIR, REPO_CONFIG_FILE
from .. import service
from ..context import CliError, project_root, store_credentials, write_repo_config
from ..output import done, me, out, style
from . import Registry
from .server import DEFAULT_PORT
from .setup import EXCLUDE_HEADER, join_command, warn_without_mcp

START_TIMEOUT = 15.0
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def register(r: Registry) -> None:
    p = r.add(
        "up",
        up,
        "set this repo up on Ensemble in one step, or repair it: starts the local server if it is down "
        "and reinstalls missing hooks or .mcp.json (safe to re-run)",
    )
    p.add_argument("--server", help="use this team server instead of one on this machine")
    p.add_argument("--admin-token", help="the team server's admin token (default $ENSEMBLE_ADMIN_TOKEN)")
    p.add_argument("--name", help="project name (default: the repo folder's name)")
    p.add_argument("--as", dest="member", metavar="NAME", help="your member name (default: from git config)")
    p.add_argument("--policy", choices=POLICIES, default="guarded")
    p.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"port for a new local server (default {DEFAULT_PORT}); a repo already set up keeps its own",
    )
    p.add_argument(
        "--show-join",
        action="store_true",
        help="print the join line for another member again (only printed when the project is created)",
    )
    p.add_argument(
        "--scope",
        choices=installer.SCOPES,
        help="where to install the hooks: default local for a server on this machine (nothing to commit), "
        "project for a team server (commit the files so teammates get them)",
    )
    p.add_argument(
        "--judge",
        choices=JUDGES,
        help="the local server's semantic judge, remembered across restarts: auto (Claude API when a key is "
        "set), claude-code (through your Claude Code login), openai (an OpenAI-compatible endpoint such as a "
        "local model: --judge-url, --judge-model), off",
    )
    p.add_argument(
        "--judge-url", metavar="URL", help="with --judge openai: the API base, e.g. http://localhost:11434/v1"
    )
    p.add_argument("--judge-model", metavar="NAME", help="with --judge openai: the model, e.g. qwen3:8b")
    p.add_argument(
        "--service",
        action="store_true",
        help="run the local server as a login service (launchd/systemd) so it survives reboots",
    )
    p.add_argument(
        "--agents",
        default="auto",
        metavar="LIST",
        help="other agents to set up besides Claude Code: auto (default: those found on this machine), none, "
        "or a list such as codex,gemini,cursor",
    )
    p.add_argument(
        "--git-sync",
        action="store_true",
        help="coordinate with teammates without a server: share work through the repository's git remote "
        "(commits .ensemble/team.json; each teammate runs `ensemble up` in their clone)",
    )
    p.add_argument(
        "--remote", default="origin", help="with --git-sync: the git remote to sync through (default origin)"
    )
    p.add_argument(
        "--allow-public",
        action="store_true",
        help="with --git-sync: sync even though anyone can read the remote (they could read what is shared)",
    )
    p.add_argument(
        "--mcp",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="--no-mcp: give the agents no Ensemble MCP server; hooks still brief and warn them, and they "
        "message and declare work with the CLI (ensemble msg, ensemble intent). Remembered for this clone",
    )
    r.add("down", down, "stop the local server `ensemble up` started (and remove its login service)")


# --------------------------------------------------------------------------- local server


def data_home() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "ensemble")


def _path(name: str) -> str:
    return os.path.join(data_home(), name)


def _read_json(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_private(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


def local_admin_token() -> str:
    """The local server's admin token: made once, then reused (mode 0600)."""
    path = _path("admin_token")
    try:
        with open(path, encoding="utf-8") as f:
            token = f.read().strip()
        if token:
            return token
    except OSError:
        pass
    token = "adm_" + secrets.token_urlsafe(24)
    _write_private(path, token + "\n")
    return token


def is_local(server: str) -> bool:
    return (urlparse(server).hostname or "") in LOCAL_HOSTS


def healthy(server: str) -> bool:
    try:
        Client(server, timeout=1.0).health()
    except (Unreachable, ApiError):
        return False
    return True


JUDGES = ("auto", "claude-code", "openai", "off")


def local_settings() -> dict[str, Any]:
    """What `ensemble up` remembers for the local server (judge, …), so a restart keeps it."""
    return _read_json(_path("local.json"))


def save_local_settings(**values: Any) -> None:
    os.makedirs(data_home(), mode=0o700, exist_ok=True)
    _write_private(_path("local.json"), json.dumps({**local_settings(), **values}, indent=2) + "\n")


def server_env() -> dict[str, str]:
    """Settings for the local server: the remembered ones, unless this shell sets its own."""
    settings = local_settings()
    env: dict[str, str] = {}
    for var, key in (
        ("ENSEMBLE_SEMANTIC", "semantic"),
        ("ENSEMBLE_CLAUDE_BIN", "claude_bin"),
        ("ENSEMBLE_JUDGE_URL", "judge_url"),
        ("ENSEMBLE_JUDGE_MODEL", "judge_model"),
    ):
        value = os.environ.get(var) or settings.get(key)
        if isinstance(value, str) and value:
            env[var] = value
    return env


def _wait_healthy(url: str, proc: subprocess.Popen[bytes] | None = None) -> bool:
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if healthy(url):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(0.1)
    return False


def ensure_local_server(port: int) -> tuple[str, bool]:
    """``(url, started)``: the local server's URL, starting it in the background if it is not up."""
    url = f"http://127.0.0.1:{port}"
    if healthy(url):
        return url, False
    platform = service.supported()
    if platform and service.installed(platform):  # the login service runs it: wake that instead
        # Right after a crash launchd may refuse a kickstart while it throttles the respawn (5 s), which
        # it does on its own: ask, then wait for the server either way.
        service.restart(platform)
        if _wait_healthy(url):
            return url, True
        raise CliError(f"the Ensemble login service did not start; see {_path('server.log')}")
    if not server_extra_installed():
        raise CliError(
            'the local server needs the server extra: install "ensemble-agents[server,mcp]" the way you '
            "installed ensemble (pip, pipx or uv tool), or join a team server with `ensemble up --server URL`"
        )
    os.makedirs(data_home(), mode=0o700, exist_ok=True)
    local_admin_token()  # made before the server reads it
    start = os.path.getsize(_path("server.log")) if os.path.exists(_path("server.log")) else 0
    log = open(_path("server.log"), "ab")  # noqa: SIM115 - handed to the child, which outlives us
    proc = subprocess.Popen(
        service.command(sys.executable, port, data_home()),
        env={**os.environ, **server_env()},
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
    log.close()
    if _wait_healthy(url, proc):
        _write_private(_path("server.json"), json.dumps({"pid": proc.pid, "url": url}) + "\n")
        return url, True
    said = _log_tail(_path("server.log"), start)
    hint = f": {said}" if said else f" (is port {port} in use?)"
    raise CliError(f"the local server did not start{hint}. Its log: {_path('server.log')}")


def server_extra_installed() -> bool:
    """Whether this install can run the server (``mcp`` alone brings uvicorn but not FastAPI)."""
    return all(importlib.util.find_spec(name) is not None for name in ("fastapi", "uvicorn", "pydantic"))


def _log_tail(path: str, start: int) -> str:
    """The last line the server wrote to its log after *start* (where this attempt began)."""
    try:
        with open(path, "rb") as f:
            f.seek(start)
            lines = [line.strip() for line in f.read().decode("utf-8", "replace").splitlines() if line.strip()]
    except OSError:
        return ""
    return lines[-1][:300] if lines else ""


STOP_SIGNALS = (("SIGTERM", 6.0), ("SIGINT", 3.0), ("SIGKILL", 3.0))
"""How the local server is stopped, and how long each gets. It ends its live connections itself within 3 s;
one from before 0.2.2 waits for them until a SIGINT after the SIGTERM. SQLite survives a SIGKILL."""


def _is_server(pid: int) -> bool:
    """Whether *pid* is still an Ensemble server: after a reboot its number may be another program's."""
    try:
        res = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True  # no `ps` here (Windows): trust server.json
    return "ensemble serve" in res.stdout or bool(res.stderr.strip())  # a `ps` without these options: same


def _gone(pid: int, wait: float) -> bool:
    deadline = time.monotonic() + wait
    while True:
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)  # reap it if it was our own child
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def _stop_hand_started() -> dict[str, Any] | None:
    """Stop the server `up` started by hand (not the login service); its state, or ``None``. Returns only
    once the process is gone, so a successor never shares its database."""
    state = _read_json(_path("server.json"))
    pid = state.get("pid")
    if not isinstance(pid, int):
        return None
    if _is_server(pid):
        for name, wait in STOP_SIGNALS:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, getattr(signal, name, signal.SIGTERM))
            if _gone(pid, wait):
                break
        else:
            raise CliError(f"the local server (pid {pid}) did not stop; end that process, then try again")
    os.remove(_path("server.json"))
    return state


def install_service(port: int) -> None:
    """Run the local server as a login service from now on (it starts at login and after a crash)."""
    platform = service.supported()
    if platform is None:
        raise CliError("--service works on macOS (launchd) and Linux (systemd)")
    local_admin_token()
    _stop_hand_started()
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **server_env()}
    if os.environ.get("XDG_CONFIG_HOME"):
        env["XDG_CONFIG_HOME"] = os.environ["XDG_CONFIG_HOME"]
    spec = service.spec(platform, sys.executable, port, data_home(), env)
    try:
        service.install(spec)
    except OSError as error:
        raise CliError(str(error)) from None
    if not _wait_healthy(f"http://127.0.0.1:{port}"):
        raise CliError(f"the login service was installed but the server did not answer; see {_path('server.log')}")
    save_local_settings(service_port=port)
    done(f"The local server now runs as a login service ({spec.path}): it starts again after a reboot")


def set_judge(judge: str, url: str = "", model: str = "") -> None:
    claude = ""
    if judge == "claude-code":
        claude = shutil.which("claude") or ""
        if not claude:
            raise CliError("--judge claude-code needs the `claude` CLI (Claude Code) on PATH")
    if judge == "openai" and not (url and model):
        raise CliError("--judge openai needs --judge-url (e.g. http://localhost:11434/v1) and --judge-model")
    if judge != "openai":
        url = model = ""
    save_local_settings(semantic=judge, claude_bin=claude, judge_url=url, judge_model=model)


def local_server_url() -> str | None:
    """The URL of the server `ensemble up` runs on this machine, if it started one."""
    url = _read_json(_path("server.json")).get("url")
    if isinstance(url, str) and url:
        return url
    platform = service.supported()
    if platform and service.installed(platform):
        return f"http://127.0.0.1:{local_settings().get('service_port', DEFAULT_PORT)}"
    return None


def stale_build(server: str) -> bool:
    """Whether the server answers from an install older than this one (started before `ensemble update`)."""
    try:
        health = Client(server, timeout=1.0).health()
    except (Unreachable, ApiError):
        return False
    return health.get("build") != compat.build()


def restart_local_server(port: int) -> None:
    """Restart the local server so it picks up changed settings."""
    platform = service.supported()
    if platform and service.installed(platform):
        install_service(port)  # rewrites the definition with the new settings
        return
    _stop_hand_started()
    ensure_local_server(port)


def down(_: argparse.Namespace) -> int:
    platform = service.supported()
    if platform and service.uninstall(platform):
        done("Stopped the local server and removed its login service")
        return 0
    state = _stop_hand_started()
    if state is None:
        out("No local server started by `ensemble up`.")
        return 0
    done(f"Stopped the local server ({state.get('url')}, pid {state.get('pid')})")
    return 0


# --------------------------------------------------------------------------- up


def default_member(root: str) -> str:
    raw = git.run("config", "user.name", cwd=root) or os.environ.get("USER") or "me"
    name = re.sub(r"[^A-Za-z0-9_.\-]+", "-", raw.strip().lower()).strip("-._")[:39]
    return name if name and name != "all" else "me"


def sibling_config(root: str) -> dict[str, str] | None:
    """The Ensemble config of another worktree of this repository, if one has it."""
    listing = git.run("worktree", "list", "--porcelain", cwd=root) or ""
    for line in listing.splitlines():
        if not line.startswith("worktree "):
            continue
        other = line.removeprefix("worktree ").strip()
        if os.path.realpath(other) == os.path.realpath(root):
            continue
        data = _read_json(os.path.join(other, REPO_CONFIG_DIR, REPO_CONFIG_FILE))
        if isinstance(data.get("server"), str) and isinstance(data.get("project_id"), str):
            return {"server": data["server"], "project_id": data["project_id"], "root": other}
    return None


def wanted_agents(raw: str) -> list[str]:
    """``--agents``: ``auto`` (the agents found on this machine), ``none``, or a comma-separated list."""
    value = (raw or "auto").strip().lower()
    if value == "auto":
        return agent_installer.detected()
    if value == "none":
        return []
    # Claude Code is always set up; naming it is fine
    agents = [x.strip() for x in value.split(",") if x.strip() and x.strip() not in ("claude-code", "claude")]
    unknown = [x for x in agents if x not in agent_installer.AGENTS]
    if unknown:
        raise CliError(f"unknown agent(s) {', '.join(unknown)}: use {', '.join(agent_installer.AGENTS)}, auto or none")
    return agents


def set_up_other_agents(root: str, agents: list[str], managed: bool) -> list[str]:
    """Install the hooks of *agents* that aren't installed yet; returns every one now set up.

    One machine (*managed*): new files stay out of git. A config file the repository already tracks is
    a team's: it is left alone, with how to add Ensemble to it.
    """
    present = set(agent_installer.installed(root))
    wanted = installer.mcp_wanted(root)
    ready: list[str] = []
    for agent in agents:
        if agent in present:
            if not wanted:
                agent_installer.remove_mcp(root, agent, shared=False)
            elif not agent_installer.has_mcp(root, agent):  # turned back on (--mcp)
                agent_installer.install(root, agent)
            ready.append(agent)
            continue
        name = agent_installer.NAMES[agent]
        if agent == "codex" and agent_installer.codex_plugin_enabled() and not wanted:
            done(f"{name}: hooks come from the Ensemble plugin (no MCP server: --no-mcp)")
            ready.append(agent)
            continue
        if agent == "codex" and agent_installer.codex_plugin_enabled():
            # the plugin brings the hooks; the MCP server is per repository
            mcp = agent_installer.FILES[agent][1]
            if not agent_installer.has_codex_mcp(root):
                new_mcp = not os.path.exists(os.path.join(root, mcp))
                agent_installer.install(root, agent, hooks=False)
                if managed and new_mcp:
                    exclude_from_git(root, [mcp])
                done(f"{name}: hooks come from the Ensemble plugin; set up its MCP server ({mcp})")
                out(style.dim(f"  {agent_installer.NOTES[agent]}"))
            ready.append(agent)
            continue
        files = agent_installer.files(agent, mcp=wanted)
        tracked = [f for f in files if git.run("ls-files", "--error-unmatch", f, cwd=root) is not None]
        if managed and tracked:
            out(style.dim(f"{name}: found, but {tracked[0]} is shared in git; add Ensemble to it with "
                          f"`{me()} install --agent {agent}` (then commit it)"))  # fmt: skip
            continue
        # the MCP file too when it isn't written now: `up --mcp` may add it later
        new = [f for f in agent_installer.files(agent) if not os.path.exists(os.path.join(root, f))]
        agent_installer.install(root, agent)
        if managed:
            exclude_from_git(root, new)
        done(f"Set up {name} too ({', '.join(files)})")
        out(style.dim(f"  {agent_installer.note(agent, mcp=wanted)}"))
        ready.append(agent)
    return ready


def exclude_from_git(root: str, patterns: list[str]) -> None:
    """Add *patterns* to the repo's untracked-and-unshared ignore list (``.git/info/exclude``)."""
    common = (git.run("rev-parse", "--git-common-dir", cwd=root) or "").strip()
    if not common:
        return
    path = os.path.join(common if os.path.isabs(common) else os.path.join(root, common), "info", "exclude")
    try:
        with open(path, encoding="utf-8") as f:
            present = set(f.read().splitlines())
    except OSError:
        present = set()
    missing = [p for p in patterns if p not in present]
    if missing:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n{EXCLUDE_HEADER}\n" + "\n".join(missing) + "\n")


def share_with_git(root: str, patterns: list[str]) -> list[str]:
    """Take *patterns* out of the lines `ensemble up` added to ``.git/info/exclude`` (files the team now
    commits, such as ``.mcp.json`` after ``ensemble install --scope project``); returns those removed."""
    common = (git.run("rev-parse", "--git-common-dir", cwd=root) or "").strip()
    if not common:
        return []
    path = os.path.join(common if os.path.isabs(common) else os.path.join(root, common), "info", "exclude")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    kept: list[str] = []
    removed: list[str] = []
    ours = False
    for line in lines:
        if line.startswith("#") or not line.strip():
            ours = line.strip() == EXCLUDE_HEADER
        elif ours and line in patterns:
            removed.append(line)
            continue
        kept.append(line)
    if removed:
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(kept) + "\n")
    return removed


def is_managed(project_id: str, server: str) -> bool:
    """Whether *project_id* lives on the server `ensemble up` runs on this machine."""
    known = _read_json(_path("projects.json")).get(project_id) or {}
    return bool(project_id and server) and known.get("server") == server.rstrip("/")


def forget_or_update_join(project_id: str, server: str, code: str) -> None:
    """After a join-code rotation: `up` must never print the old, now useless code."""
    data = _read_json(_path("projects.json"))
    if project_id in data:
        _remember_join(project_id, server, code)


def _remember_join(project_id: str, server: str, code: str) -> None:
    """Keep a local project's join code (on this machine only) so a later `up` can print it again."""
    data = _read_json(_path("projects.json"))
    data[project_id] = {"server": server, "join_code": code}
    _write_private(_path("projects.json"), json.dumps(data, indent=2) + "\n")


def share_ensemble_folder(root: str) -> None:
    """Let git see ``.ensemble/team.json``: an earlier one-machine `up` hid the whole folder."""
    common = (git.run("rev-parse", "--git-common-dir", cwd=root) or "").strip()
    if not common:
        return
    path = os.path.join(common if os.path.isabs(common) else os.path.join(root, common), "info", "exclude")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    if ".ensemble/" in lines:
        fixed = [".ensemble/config.json" if line == ".ensemble/" else line for line in lines]
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(fixed) + "\n")


def up(a: argparse.Namespace) -> int:
    root = git.toplevel(os.getcwd())
    if not root:
        raise CliError("run `ensemble up` inside a git repository")
    root = project_root(root)
    agents = wanted_agents(a.agents)  # a typo fails here, before anything is set up
    team = gitsync.team_settings(root)
    git_sync = bool(a.git_sync or team)
    remote = team["remote"] if team and not a.git_sync else a.remote
    if git_sync and a.server:
        raise CliError("--git-sync replaces a team server: leave out --server (or remove .ensemble/team.json)")
    if a.git_sync and not gitsync.Transport(root, remote).has_remote():
        raise CliError(
            f"git sync goes through the repository your team shares, and this clone has no remote {remote!r}: "
            "add it (git remote add origin URL) or name another with --remote"
        )
    if git_sync and gitsync.in_cloud_session():
        # a name of its own: see gitsync.cloud_member
        a.member = gitsync.cloud_member(a.member or os.environ.get("ENSEMBLE_NAME") or default_member(root))
        # The container's remote-tracking branches can be days behind the commit it checked out (measured:
        # origin/main three commits back), and unmerged work is measured from the merge-base with them:
        # files the shared branch already has looked "added", and two sessions "both created" them.
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["git", "-C", root, "fetch", "--quiet", "--no-tags", remote],
                capture_output=True,
                timeout=30,
                check=False,
            )
    allow_public = bool(a.allow_public or (team and team["public"]))
    if git_sync and not allow_public and gitsync.in_cloud_session():
        # The session's proxy signs every request, so a read "without credentials" always works here:
        # trust the check the person who committed team.json made from their own machine.
        if not team:
            raise CliError(
                "a cloud session can't tell whether anyone can read the remote (its proxy adds credentials "
                "to every request): set up git sync from your own machine and commit .ensemble/team.json, "
                "or pass --allow-public if anyone may read what it shares"
            )
    elif git_sync and not allow_public and gitsync.publicly_readable(root, remote):
        raise CliError(
            f"anyone can read the remote {remote!r}, so they could read what git sync shares there: your team's "
            "intents, file names, agents' focus and messages (never code). Use a team server instead, sync "
            "through a private remote (--remote NAME), or pass --allow-public if that is fine"
        )
    cfg = load_config(root)
    from_worktree = ""
    if not (cfg.server and cfg.project_id):
        sibling = sibling_config(root)
        if sibling:  # another worktree of this repo is on Ensemble already: same project, not a new one
            write_repo_config(root, sibling["server"], sibling["project_id"], force=False)
            from_worktree = sibling["root"]
            cfg = load_config(root)
    join_line = ""
    managed = False
    """Whether this project lives on the server `ensemble up` runs on this machine (vs a team server)."""
    if cfg.server and cfg.project_id:
        server = cfg.server
        known = _read_json(_path("projects.json")).get(cfg.project_id) or {}
        managed = known.get("server") == server
        if managed and not healthy(server):
            ensure_local_server(urlparse(server).port or DEFAULT_PORT)
            done(f"Started the local server again ({server})")
        elif managed and stale_build(server):
            restart_local_server(urlparse(server).port or DEFAULT_PORT)
            done(f"Restarted the local server ({server}): it was running an older install of Ensemble")
        elif not healthy(server):
            raise CliError(f"the team server {server} is not reachable; whoever runs it must start it again")
        if not cfg.token:
            raise CliError(
                f"this repo is on project {cfg.project_id} at {server}, but you have no credentials: ask a "
                f"teammate for the join code and run `{join_command(server, cfg.project_id, '<code>')}`"
            )
        installer.remember_interpreter(root)
        who = style.bold(cfg.member or "?")
        if from_worktree:
            done(f"Using the project of worktree {from_worktree} ({cfg.project_id}) as {who}")
        else:
            done(f"Already on Ensemble: project {cfg.project_id} as {who}")
        if managed and a.show_join:
            join_line = join_command(server, cfg.project_id, known["join_code"])
    else:
        if a.server:
            server = a.server.rstrip("/")
            token = a.admin_token or os.environ.get("ENSEMBLE_ADMIN_TOKEN")
            if not token:
                raise CliError("creating a project on a team server needs its admin token: --admin-token")
        else:
            server, started = ensure_local_server(a.port)
            token = local_admin_token()
            managed = True
            if started:
                done(f"Started a local server on {style.cyan(server)} (data in {data_home()})")
        name = a.name or os.path.basename(root)
        try:
            res = Client(server).create_project(token, name, a.policy, admin_name=a.member or default_member(root))
        except ApiError as error:
            if error.status in (401, 403) and not a.server:
                raise CliError(
                    f"another Ensemble server already runs on port {a.port} (not one `ensemble up` started for "
                    f"you); stop it or pick another port with --port"
                ) from None
            raise
        project_id = res["project"]["id"]
        write_repo_config(root, server, project_id, force=False)
        store_credentials(server, project_id, res["admin_token"], res["admin_member"]["name"])
        done(f"Created project {style.bold(name)} as {style.bold(res['admin_member']['name'])} (admin)")
        join_line = join_command(server, project_id, res["join_code"])
        if managed:
            _remember_join(project_id, server, res["join_code"])

    if (a.judge or a.service) and not managed:
        raise CliError(
            "--judge and --service set up the server on this machine; a team server is configured by "
            "whoever runs it (docs/DEPLOYMENT.md)"
        )
    if managed:
        port = urlparse(server).port or DEFAULT_PORT
        remembered = local_settings()
        wanted = (a.judge, a.judge_url or "", a.judge_model or "")
        current = (remembered.get("semantic"), remembered.get("judge_url", ""), remembered.get("judge_model", ""))
        if a.judge and wanted != current:
            set_judge(*wanted)
            install_service(port) if a.service else restart_local_server(port)
            done(f"Semantic judge: {a.judge} (remembered for this machine's server)")
        elif a.service:
            install_service(port)

    if a.mcp is not None:
        installer.set_mcp_wanted(root, a.mcp)
    state = installer.inspect(root)
    mcp_existed = os.path.exists(installer.mcp_path(root))
    stale = "local" in state.outdated  # hooks of an older Ensemble (committed ones: `doctor` says so)
    unwanted = state.mcp_registered and not state.mcp_wanted  # just turned off: take ours out
    teams = unwanted and installer.tracked(root, installer.MCP_FILE)  # unless the team committed it
    if not state.hooked or not state.mcp_ready or stale or (unwanted and not teams):
        scope: installer.Scope = a.scope or ("local" if managed else "project")
        if stale and not a.scope:
            scope = "local"
        report = installer.install(root, scope)
        hooks_written = (not state.hooked or stale) and not report.plugin
        what = [
            f"Claude Code hooks ({os.path.relpath(report.settings_path, root)})" if hooks_written else "",
            "the MCP server entry (.mcp.json)" if not state.mcp_ready else "",
        ]
        if unwanted and not teams:
            done("Removed Ensemble's MCP server (--no-mcp): agents use the CLI instead")
        elif not state.mcp_wanted and not teams:
            done("No MCP server (--no-mcp): agents message and declare work with the CLI")
        if any(what):
            verb = "Updated" if stale and state.mcp_ready else "Repaired"
            done(
                f"{'Installed' if not (state.hooked or state.mcp_registered) else verb} "
                + " and ".join(w for w in what if w)
            )
        if report.plugin:
            done("Claude Code hooks come from the Ensemble plugin")
    elif state.mcp_wanted:
        done("Claude Code hooks and MCP server already installed")
    else:
        done("Claude Code hooks already installed" + ("" if teams else " (no MCP server: --no-mcp)"))
    if teams:
        out(style.yellow("! Left the team's committed .mcp.json alone: its Ensemble server stays here too."))
    if state.mcp_wanted:
        warn_without_mcp()
    if managed:  # one machine: nothing for git to show or commit (but team.json, with git sync)
        folder = ".ensemble/config.json" if git_sync else ".ensemble/"
        hidden = [folder, ".claude/settings.local.json"] + ([] if mcp_existed else [".mcp.json"])
        if git_sync:
            share_ensemble_folder(root)
        exclude_from_git(root, hidden)
    others = set_up_other_agents(root, agents, managed)
    if git_sync and managed:
        if team is None or team["remote"] != remote or (a.allow_public and not team["public"]):
            gitsync.write_team_settings(root, remote, public=allow_public)
            done(f"Turned on git sync through {style.bold(remote)} (.ensemble/team.json): no team server needed")
        from .sync import run_round  # noqa: PLC0415 (only with git sync)

        synced = run_round(root, remote, quiet=True).published
        if not synced:
            out(style.yellow("  Teammates won't see your work until that works; `ensemble sync` tries again."))
    elif git_sync:
        out(style.yellow("! This repo uses git sync (.ensemble/team.json), but this checkout is on a team server."))

    out()
    names = ", ".join(["Claude Code", *(agent_installer.NAMES[x] for x in others)])
    out(f"Ready. Start your agents ({names}) in {style.bold(root)}; they now share one picture of the work.")
    cli = me()
    out(f"  team status:  {style.cyan(cli + ' status')}      dashboard:  {style.cyan(cli + ' dashboard')}")
    if managed:
        out(f"  see it work:  {style.cyan(cli + ' demo')} (a pretend teammate shows what your agent is told)")
        worktree, again = style.cyan("git worktree add ../<dir>"), style.cyan(cli + " up")
        out(f"  another agent's checkout:  {worktree}, then {again} there")
        if git_sync:
            tracked = git.run("ls-files", "--error-unmatch", ".ensemble/team.json", cwd=root) is not None
            if not tracked:
                out(f"  teammates:  commit and push {style.cyan('.ensemble/team.json')}; each pulls, then runs "
                    f"{style.cyan('ensemble up')} in their clone (no server, no join code)")  # fmt: skip
            else:
                out(f"  teammates:  each runs {style.cyan('ensemble up')} in their clone; work syncs through {remote}")
            name = load_config(root).member or default_member(root)
            out(style.dim(f"  you sync as {name}; `{cli} sync --status` shows teammates"))
            if not os.path.exists(gitsync.key_path(root, name)):
                out(
                    style.dim(f"  so nobody can pose as you: `{cli} sync --key`, then commit .ensemble/keys/{name}.pub")
                )
        elif join_line:
            out(f"  a separate clone, as another member:  {style.cyan(join_line.replace('ensemble ', cli + ' ', 1))}")
        else:
            out(f"  a separate clone, as another member:  {style.cyan(cli + ' up --show-join')} prints the join line")
        if not git_sync:
            out(style.dim("  (this server is reachable from this machine only; see docs/DEPLOYMENT.md to share it)"))
    elif join_line:
        out(f"  for teammates:  {style.cyan(join_line)}")
        shared = [".ensemble/config.json", ".claude/settings.json"] + ([".mcp.json"] if state.mcp_wanted else [])
        shared += sorted({f for agent in others for f in agent_installer.FILES[agent][: 2 if state.mcp_wanted else 1]})
        out(style.dim(f"  commit {', '.join(shared)} so teammates get them"))
    return 0
