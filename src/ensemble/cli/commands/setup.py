"""Getting a repo onto Ensemble: ``init``, ``join``, ``install``, ``uninstall``, ``doctor``, ``dashboard``."""

from __future__ import annotations

import argparse
import os
import shutil
from collections.abc import Callable
from typing import Any

from ... import __version__, compat
from ...client import ApiError, Client, Unreachable, git, ledger, load_config
from ...client.config import REPO_NAME, Config, credentials_path
from ...daemon import control, gitsync
from ...daemon.runtime import SUPPORTED, Runtime
from ...domain import POLICIES
from ...integrations.agents import installer as agent_installer
from ...integrations.claude_code import installer
from ..context import (
    CliError,
    check_repo_config,
    project_root,
    require_project,
    store_credentials,
    write_repo_config,
)
from ..output import check_line, done, me, out, style
from . import Registry

DOCTOR_TIMEOUT = 5.0


def register(r: Registry) -> None:
    p = r.add("init", init, "create a project on a server and configure this repo")
    p.add_argument("--server", required=True)
    p.add_argument("--admin-token", required=True)
    p.add_argument("--name", required=True, help="project name")
    p.add_argument("--as", required=True, metavar="NAME", dest="member", help="your member name")
    p.add_argument("--policy", choices=POLICIES, default="guarded")
    p.add_argument("--force", action="store_true", help="overwrite an existing .ensemble/config.json")

    p = r.add("join", join, "join a project with a join code")
    p.add_argument("server")
    p.add_argument("--project", required=True)
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True, help="your member name")
    p.add_argument("--force", action="store_true", help="overwrite an existing .ensemble/config.json")

    p = r.add("login", login, "join this repo's project with your GitHub account (no join code needed)")
    p.add_argument("--name", help="member name (default: your GitHub login)")
    p.add_argument(
        "--private-repo",
        action="store_true",
        help="let the server check your access to a private repo (asks GitHub for the 'repo' scope, used once)",
    )
    p.add_argument("--no-browser", action="store_true", help="don't open the GitHub page, just print it")
    p = r.add("repo", repo, "name this repository in a project that spans several (its paths become NAME/…)")
    p.add_argument("name", help="this repository's name in the project, e.g. backend ('' to remove)")
    p.add_argument(
        "--from",
        dest="source",
        metavar="CHECKOUT",
        help="add this repository to the project of another checkout on this machine (e.g. ../backend)",
    )
    p = r.add("install", install, "install an agent's hooks + MCP server into this repo (Claude Code by default)")
    p.add_argument(
        "--agent",
        choices=("claude-code", *agent_installer.AGENTS),
        default="claude-code",
        help="claude-code (default): .claude/ and .mcp.json; codex: .codex/; gemini: .gemini/settings.json; "
        "cursor: .cursor/ (agents without hooks: `ensemble run -- <command>`)",
    )
    p.add_argument(
        "--scope",
        choices=installer.SCOPES,
        default="project",
        help="project (default): .claude/settings.json, committed so teammates get it; "
        "local: .claude/settings.local.json, this clone only",
    )
    p.add_argument("--statusline", action="store_true", help="show team status in Claude Code's status line")
    p = r.add("uninstall", uninstall, "remove Ensemble hooks and MCP entry from this repo")
    p.add_argument(
        "--all",
        action="store_true",
        help="also stop this repo's daemon and remove its untracked .ensemble/ files, git config and "
        ".git/info/exclude lines: the repo as it was before `ensemble up`",
    )
    p = r.add("run", run, "run an agent without hooks (Aider, …) as a session: its file changes are recorded")
    p.add_argument("--focus", help="what it works on (default: its --message, if any)")
    p.add_argument("command", nargs=argparse.REMAINDER, help="-- then the agent's command line")

    r.add("doctor", doctor, "diagnose configuration and connectivity")
    p = r.add("dashboard", dashboard, "open the live dashboard")
    p.add_argument("--no-open", action="store_true", help="only print the URL")


def warn_without_mcp() -> None:
    if not installer.mcp_importable():
        out(
            style.yellow(
                f"! Claude Code won't get the ensemble tools: the MCP server needs {installer.MCP_INSTALL_HINT}"
            )
        )


def join_command(server: str, project_id: str, code: str) -> str:
    return f"ensemble join {server} --project {project_id} --code {code} --name <their-name>"


def init(a: argparse.Namespace) -> int:
    server = a.server.rstrip("/")
    res = Client(server).create_project(a.admin_token, a.name, a.policy, admin_name=a.member)
    project_id = res["project"]["id"]
    admin = res["admin_member"]["name"]
    path = write_repo_config(project_root(), server, project_id, force=a.force)
    store_credentials(server, project_id, res["admin_token"], admin)
    installer.remember_interpreter(project_root())
    done(f"Created project {style.bold(a.name)} ({project_id}), policy {res['project']['settings']['policy']}")
    done(f"Wrote {os.path.relpath(path)} (commit it so teammates find the server)")
    done(f"Saved your credentials as {style.bold(admin)} (admin)")
    out()
    out(f"Join code: {style.bold(style.yellow(res['join_code']))}")
    out("Teammates run:")
    out(f"  {style.cyan(join_command(server, project_id, res['join_code']))}")
    out()
    out(f"Next: {style.cyan('ensemble install')} to wire Claude Code hooks + MCP into this repo.")
    return 0


def join(a: argparse.Namespace) -> int:
    server = a.server.rstrip("/")
    check_repo_config(project_root(), server, a.project, force=a.force)  # before the name is taken on the server
    res = Client(server).join(a.project, a.code, a.name)
    path = write_repo_config(project_root(), server, a.project, force=a.force)
    store_credentials(server, a.project, res["token"], res["member"]["name"])
    root = project_root()
    installer.remember_interpreter(root)
    done(f"Joined project {style.bold(res['project']['name'])} as {style.bold(res['member']['name'])}")
    done(f"Repo config: {os.path.relpath(path)}; your token: {credentials_path()}")
    warn_without_mcp()
    state = installer.inspect(root)
    if state.hooked and state.mcp_ready:
        out(f"Hooks are already set up in this repo. Check: {style.cyan(me() + ' doctor')}; then start Claude Code.")
    else:
        out(f"Next: {style.cyan(me() + ' install')} (once per clone), then start Claude Code as usual.")
    return 0


def login(a: argparse.Namespace) -> int:
    import webbrowser  # noqa: PLC0415

    from ...client import github_device  # noqa: PLC0415

    root = project_root()
    cfg = load_config(root)
    if not (cfg.server and cfg.project_id):
        raise CliError(
            "this repo has no .ensemble/config.json: ask whoever set the project up to commit it "
            "(or join with a code: ensemble join)"
        )
    client = Client(cfg.server)
    try:
        auth = client.github_auth()
    except ApiError as e:
        if e.status == 404:
            raise CliError(f"{cfg.server} has no GitHub login; join with a code instead (ensemble join)") from None
        raise
    web, client_id = str(auth["web_url"]), str(auth["client_id"])
    code = github_device.start(web, client_id, "repo" if a.private_repo else "")
    out(f"Open {style.cyan(code.verification_uri)} and enter the code {style.bold(style.yellow(code.user_code))}")
    if not a.no_browser:
        webbrowser.open(code.verification_uri)
    out(style.dim("Waiting for GitHub…"))
    token = github_device.wait_for_token(web, client_id, code)
    res = client.github_login(cfg.project_id, token, a.name)
    store_credentials(cfg.server, cfg.project_id, res["token"], res["member"]["name"])
    installer.remember_interpreter(root)
    done(f"Signed in to {style.bold(res['project']['name'])} as {style.bold(res['member']['name'])}")
    out(style.dim("A token from an earlier login on another machine stops working now: log in there again."))
    state = installer.inspect(root)
    if state.hooked and state.mcp_ready:
        out(f"Hooks are already set up in this repo. Check: {style.cyan(me() + ' doctor')}; then start your agent.")
    else:
        out(f"Next: {style.cyan(me() + ' install')} (once per clone), then start your agent.")
    return 0


def install(a: argparse.Namespace) -> int:
    root = project_root()
    if a.agent != "claude-code":
        return _install_agent(root, a.agent)
    report = installer.install(root, a.scope, statusline=a.statusline)
    if a.scope == "local" and report.scope == "project":
        done("This repo's committed hooks already run your install here; nothing to add (committed files untouched)")
    else:
        verb = "Updated" if report.replaced_existing else "Installed"
        if report.plugin:
            done("Claude Code hooks: from the Ensemble plugin (nothing written to this clone's settings)")
        else:
            done(f"{verb} {report.hooks_installed} Claude Code hooks in {os.path.relpath(report.settings_path)}")
    if report.scope == "project":
        from .quickstart import share_with_git  # noqa: PLC0415 (quickstart imports this module)

        files = [os.path.relpath(p, root) for p in (report.settings_path, report.mcp_path)]
        for path in share_with_git(root, files):
            done(f"Took {path} out of .git/info/exclude (`ensemble up` kept it there): commit it with the hooks")
    if report.moved_from:
        target = installer.SETTINGS_FILES[report.scope]
        done(f"Removed Ensemble hooks from {os.path.relpath(report.moved_from)} (now in {target})")
    mcp = os.path.relpath(report.mcp_path)
    wanted = installer.mcp_wanted(root)
    if not wanted:
        removed = f": removed ours from {mcp}" if report.mcp_changed else ""
        done(f"No MCP server (this clone was set up with --no-mcp){removed}")
    elif report.mcp_changed:
        done(f"Registered MCP server '{installer.MCP_SERVER_NAME}' in {mcp}")
    else:
        done(f"MCP server '{installer.MCP_SERVER_NAME}' already in {mcp}")
    if report.statusline == "installed":
        done("Added Ensemble to Claude Code's status line")
    elif report.statusline == "kept":
        out(style.yellow("! Kept your own status line; add `ensemble statusline` to it to show team status."))
    if not load_config(root).complete:
        out(style.yellow("! This repo has no Ensemble credentials yet; hooks stay silent until you `ensemble join`."))
    if wanted:
        warn_without_mcp()
    return 0


AGENT_NAMES = agent_installer.NAMES


def _install_agent(root: str, agent: str) -> int:
    report = agent_installer.install(root, agent)
    name = AGENT_NAMES[agent]
    done(f"Installed {name} hooks in {os.path.relpath(report.hooks_path)}")
    wanted = installer.mcp_wanted(root)
    if wanted:
        done(f"Registered MCP server '{installer.MCP_SERVER_NAME}' in {os.path.relpath(report.mcp_path)}")
    else:
        done("No MCP server (this clone was set up with --no-mcp)")
    out(style.dim(agent_installer.note(agent, mcp=wanted)))
    if not load_config(root).complete:
        out(style.yellow("! This repo has no Ensemble credentials yet; hooks stay silent until you `ensemble join`."))
    if wanted:
        warn_without_mcp()
    return 0


def run(a: argparse.Namespace) -> int:
    from ...daemon.runtime import SUPPORTED  # noqa: PLC0415
    from ...integrations.agents import wrap  # noqa: PLC0415

    command = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not command:
        raise CliError("give the agent's command after --, e.g. ensemble run -- aider --message 'add a size formatter'")
    project = require_project()
    if not SUPPORTED or os.environ.get("ENSEMBLE_DAEMON") == "off":
        out(style.yellow("! Without the daemon nothing records this agent's changes; it only shows as a session."))
    return wrap.run(project.cfg, command, focus=a.focus, client=project.client)


def uninstall(a: argparse.Namespace) -> int:
    root = project_root()
    report = installer.uninstall(root)
    for path, count in report.hooks_removed:
        done(f"Removed {count} hooks from {os.path.relpath(path)}")
    if report.mcp_path:
        done(f"Removed MCP server '{installer.MCP_SERVER_NAME}' from {os.path.relpath(report.mcp_path)}")
    others = [p for agent in agent_installer.AGENTS for p in agent_installer.uninstall(root, agent)]
    for path in others:
        done(f"Removed Ensemble from {os.path.relpath(path)}")
    kept = ledger.path(root)
    if kept and os.path.exists(kept):
        os.remove(kept)
        others.append(kept)
        done("Removed the local record `ensemble report` reads")
    if getattr(a, "all", False):
        others += _remove_traces(root)
    if not report.changed and not others:
        out("Nothing to remove.")
    if getattr(a, "all", False):
        out(style.dim("  Left on this machine, shared by your other repositories: the local server (`ensemble down`"))
        out(style.dim("  stops it), its data and your credentials. The command itself: `uv tool uninstall"))
        out(style.dim("  ensemble-agents` (or pipx uninstall, or delete ~/.local/share/ensemble)."))
    return 0


EXCLUDE_HEADER = "# ensemble up (this machine only)"


def _remove_traces(root: str) -> list[str]:
    """What `ensemble up` leaves in a repo besides hooks: the daemon, untracked .ensemble/ files, git
    config and the .git/info/exclude block. Tracked files (a committed team.json) are the team's: kept."""
    removed: list[str] = []
    if SUPPORTED and control.stop(Runtime.for_root(root)):
        removed.append("daemon")
        done("Stopped this repository's daemon")
    folder = os.path.join(root, ".ensemble")
    tracked = set((git.run("ls-files", "-z", "--", ".ensemble", cwd=root) or "").split("\0")) - {""}
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            rel = f".ensemble/{name}"
            if rel in tracked:
                continue
            path = os.path.join(folder, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
            removed.append(path)
            done(f"Removed {rel}")
        if not os.listdir(folder):
            os.rmdir(folder)
    for key in (installer.PYTHON_KEY, installer.MCP_KEY):
        if git.run("config", "--local", "--get", key, cwd=root):
            git.run("config", "--local", "--unset", key, cwd=root)
            removed.append(key)
            done(f"Removed git config {key}")
    common = (git.run("rev-parse", "--git-common-dir", cwd=root) or "").strip()
    exclude = os.path.join(common if os.path.isabs(common) else os.path.join(root, common), "info", "exclude")
    if common and os.path.exists(exclude):
        with open(exclude, encoding="utf-8") as f:
            lines = f.read().split("\n")
        kept: list[str] = []
        skipping = False
        for line in lines:
            if line == EXCLUDE_HEADER:
                skipping = True
                while kept and not kept[-1]:
                    kept.pop()
                continue
            if skipping and line and not line.startswith("#"):
                continue
            skipping = False
            kept.append(line)
        if kept != lines:
            with open(exclude, "w", encoding="utf-8") as f:
                f.write("\n".join(kept).rstrip("\n") + "\n")
            removed.append(exclude)
            done("Removed Ensemble's lines from .git/info/exclude")
    return removed


def check_versions(check: Callable[[bool, str, str], None], health: dict[str, Any], local: bool) -> None:
    """Whether this machine's Ensemble and the server's work together."""
    server = str(health.get("version") or "?")
    needed = str(health.get("min_client") or "")
    if needed and compat.older(__version__, needed):
        check(False, f"this machine's Ensemble ({__version__}) is too old for the server ({server})", "ensemble update")
    elif compat.older(server, compat.MIN_SERVER):
        fix = "ensemble update, then ensemble up" if local else "ask whoever runs the team server to update it"
        check(False, f"the server runs Ensemble {server}; this machine needs {compat.MIN_SERVER} or newer", fix)
    else:
        check(True, f"versions work together (this machine {__version__}, server {server})", "")


def doctor(_: argparse.Namespace) -> int:
    failures = 0

    def check(ok: bool, label: str, fix: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        check_line(ok, label, fix)

    root = project_root()
    cfg = load_config(root)
    check(
        git.run("rev-parse", "--git-dir", cwd=root) is not None,
        f"git repository ({root})",
        "run inside your repo clone",
    )
    check(
        bool(cfg.server and cfg.project_id),
        "repo config .ensemble/config.json",
        "ensemble join <server> --project ID --code CODE --name NAME",
    )
    member = f" ({cfg.member})" if cfg.member else ""
    check(
        bool(cfg.token),
        f"credentials for this project{member}",
        f"none in {credentials_path()}: ensemble join … (or set ENSEMBLE_TOKEN); if you moved them with "
        "XDG_CONFIG_HOME or ENSEMBLE_CREDENTIALS, start Claude Code with the same setting",
    )
    if cfg.server:
        client = Client.from_config(cfg, timeout=DOCTOR_TIMEOUT)
        try:
            health = client.health()
        except Unreachable as e:
            hint = (
                "start it again with `ensemble up` (a server on this machine stops on reboot)"
                if "127.0.0.1" in cfg.server or "localhost" in cfg.server
                else "is the team server up? check the URL in .ensemble/config.json"
            )
            check(False, f"server unreachable: {e.detail}", hint)
        else:
            check(True, f"server reachable ({cfg.server})")
            check_versions(check, health, _managed(cfg))
            if cfg.complete:
                try:
                    me = client.me()
                except ApiError as e:
                    check(False, f"token rejected: {e.detail}", "re-run `ensemble join` with a fresh join code")
                else:
                    who = me["member"]
                    check(True, f"token valid: {who['name']} ({who['role']}) in {me['project']['name']}")

    repair = "ensemble up (one command repairs all of this)" if _managed(cfg) else "ensemble install"
    state = installer.inspect(root)
    total = len(installer.HOOK_SPECS)
    installed = [f"{scope}: {len(events)}/{total} events" for scope, events in state.hook_events.items()]
    if state.plugin and not installed:
        installed = ["from the Ensemble Claude Code plugin"]
    detail = f"({'; '.join(installed)})" if installed else "not installed"
    check(bool(installed), f"Claude Code hooks {detail}", repair)
    for scope in state.outdated:  # an older Ensemble's hooks: e.g. no check before shell commands write files
        fix = "ensemble install --scope project, then commit the file" if scope == "project" else repair
        check(False, f"Claude Code hooks ({scope}) are from an older Ensemble", fix)
    if state.mcp_wanted:
        check(
            state.mcp_registered,
            "MCP server entry in .mcp.json" + ("" if state.mcp_registered else _mcp_problem(root)),
            repair,
        )
    elif state.mcp_registered:  # only a committed .mcp.json keeps it: see installer.install
        check(True, "MCP server: this clone wants none (--no-mcp), but the team's committed .mcp.json has it")
    else:
        check(True, "no MCP server (set up with --no-mcp): agents use `ensemble msg` and `ensemble intent`")
    if "project" in state.hook_events or state.mcp_registered or state.plugin:
        recorded = installer.recorded_interpreter(root)
        on_path = shutil.which("ensemble")
        check(
            bool(recorded or on_path),
            f"hooks can run Ensemble ({recorded or on_path or 'not found'})",
            "run `ensemble install` in this clone (it records which install to use)",
        )
    if state.mcp_registered:
        check(
            installer.mcp_importable(installer.recorded_interpreter(root)),
            "MCP server can start (the `mcp` extra is installed)",
            installer.MCP_INSTALL_HINT,
        )
    team = gitsync.team_settings(root)
    if team and cfg.project_id:
        synced = gitsync.load_state(cfg.project_id)
        own_error = (synced.get("mine") or {}).get("error")
        problems = [*synced.get("problems", []), *([own_error] if own_error else [])]
        check(
            not problems,
            f"git sync through {team['remote']}" + (f": {problems[0]}" if problems else ""),
            "ensemble sync shows what fails (pushing needs your usual git credentials for the remote)",
        )
    return 1 if failures else 0


def _managed(cfg: Config) -> bool:
    """Whether `ensemble up` set this project up on a server it runs on this machine."""
    from .quickstart import is_managed  # noqa: PLC0415 (quickstart imports this module)

    return is_managed(cfg.project_id, cfg.server)


def _mcp_problem(root: str) -> str:
    """Why .mcp.json has no ensemble entry: the file is missing, or it lacks ours (bad JSON fails earlier)."""
    return " (the file is missing)" if not os.path.exists(installer.mcp_path(root)) else " (no `ensemble` server in it)"


def dashboard(a: argparse.Namespace) -> int:
    import webbrowser  # noqa: PLC0415 (lazy: only this command opens a browser)

    cfg = require_project().cfg
    url = f"{cfg.server}/#project={cfg.project_id}&token={cfg.token}"
    out(url)
    if not a.no_open:
        webbrowser.open(url)
    return 0


def repo(a: argparse.Namespace) -> int:
    name = a.name.strip()
    if name and not REPO_NAME.match(name):
        raise CliError("a repository name is letters, digits, '.', '_' and '-' (at most 40), e.g. backend")
    root = project_root()
    if a.source:
        other = load_config(os.path.abspath(a.source))
        if not (other.server and other.project_id):
            raise CliError(f"{a.source} is not on an Ensemble project (no .ensemble/config.json there)")
        if not other.token:
            raise CliError(f"no credentials for that project on this machine: run `ensemble join` in {a.source} first")
        if os.path.realpath(other.root or "") == os.path.realpath(root):
            raise CliError("--from names this same repository; give another checkout")
        if name and name == other.repo:
            raise CliError(f"{a.source} is already called {name!r}; give this repository another name")
        server, project_id = other.server, other.project_id
    else:
        cfg = require_project()
        server, project_id = cfg.cfg.server, cfg.cfg.project_id
    path = write_repo_config(root, server, project_id, force=False, repo=name)
    if name:
        done(f"This repository is {style.bold(name)} in the project: its paths go to the server as {name}/…")
        out(style.dim("Work recorded before keeps its old paths; name repositories before work starts."))
    else:
        done("This repository's name is removed: its paths go to the server as they are")
    out(f"Commit {os.path.relpath(path, root)} so teammates' clones use the same name.")
    if a.source:
        out("Then install the hooks here: ensemble install")
    return 0
