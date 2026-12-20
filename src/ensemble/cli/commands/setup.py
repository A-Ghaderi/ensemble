"""Getting a repo onto Ensemble: ``init``, ``join``, ``install``, ``uninstall``, ``doctor``, ``dashboard``."""

from __future__ import annotations

import argparse
import os
import shutil

from ...client import ApiError, Client, Unreachable, git, load_config
from ...domain import POLICIES
from ...integrations.claude_code import installer
from ..context import project_root, require_project, store_credentials, write_repo_config
from ..output import check_line, done, out, style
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

    p = r.add("install", install, "install Claude Code hooks + MCP server into this repo")
    p.add_argument(
        "--scope",
        choices=installer.SCOPES,
        default="project",
        help="project: .claude/settings.json (committed); local: .claude/settings.local.json",
    )
    p.add_argument("--statusline", action="store_true", help="show team status in Claude Code's status line")
    r.add("uninstall", uninstall, "remove Ensemble hooks and MCP entry from this repo")

    r.add("doctor", doctor, "diagnose configuration and connectivity")
    p = r.add("dashboard", dashboard, "open the live dashboard")
    p.add_argument("--no-open", action="store_true", help="only print the URL")


def join_command(server: str, project_id: str, code: str) -> str:
    return f"ensemble join {server} --project {project_id} --code {code} --name <their-name>"


def init(a: argparse.Namespace) -> int:
    server = a.server.rstrip("/")
    res = Client(server).create_project(a.admin_token, a.name, a.policy, admin_name=a.member)
    project_id = res["project"]["id"]
    admin = res["admin_member"]["name"]
    path = write_repo_config(project_root(), server, project_id, force=a.force)
    store_credentials(server, project_id, res["admin_token"], admin)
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
    res = Client(server).join(a.project, a.code, a.name)
    path = write_repo_config(project_root(), server, a.project, force=a.force)
    store_credentials(server, a.project, res["token"], res["member"]["name"])
    done(f"Joined {style.bold(res['project']['name'])} as {style.bold(res['member']['name'])}")
    done(f"Repo config: {os.path.relpath(path)}")
    out(f"Next: {style.cyan('ensemble install')} (once per clone) then start Claude Code as usual.")
    return 0


def install(a: argparse.Namespace) -> int:
    root = project_root()
    report = installer.install(root, a.scope, statusline=a.statusline)
    verb = "Updated" if report.replaced_existing else "Installed"
    done(f"{verb} {report.hooks_installed} Claude Code hooks in {os.path.relpath(report.settings_path)}")
    if report.moved_from:
        target = installer.SETTINGS_FILES[report.scope]
        done(f"Removed Ensemble hooks from {os.path.relpath(report.moved_from)} (now in {target})")
    mcp = os.path.relpath(report.mcp_path)
    if report.mcp_changed:
        done(f"Registered MCP server '{installer.MCP_SERVER_NAME}' in {mcp}")
    else:
        done(f"MCP server '{installer.MCP_SERVER_NAME}' already in {mcp}")
    if report.statusline == "installed":
        done("Added Ensemble to Claude Code's status line")
    elif report.statusline == "kept":
        out(style.yellow("! Kept your own status line; add `ensemble statusline` to it to show team status."))
    if not load_config(root).complete:
        out(style.yellow("! This repo has no Ensemble credentials yet; hooks stay silent until you `ensemble join`."))
    return 0


def uninstall(_: argparse.Namespace) -> int:
    report = installer.uninstall(project_root())
    for path, count in report.hooks_removed:
        done(f"Removed {count} hooks from {os.path.relpath(path)}")
    if report.mcp_path:
        done(f"Removed MCP server '{installer.MCP_SERVER_NAME}' from {os.path.relpath(report.mcp_path)}")
    if not report.changed:
        out("Nothing to remove.")
    return 0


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
    check(bool(cfg.token), f"credentials for this project{member}", "ensemble join … (or set ENSEMBLE_TOKEN)")
    if cfg.server:
        client = Client.from_config(cfg, timeout=DOCTOR_TIMEOUT)
        try:
            client.health()
        except Unreachable as e:
            check(False, f"server unreachable: {e.detail}", "start it with `ensemble serve` or check the URL")
        else:
            check(True, f"server reachable ({cfg.server})")
            if cfg.complete:
                try:
                    me = client.me()
                except ApiError as e:
                    check(False, f"token rejected: {e.detail}", "re-run `ensemble join` with a fresh join code")
                else:
                    who = me["member"]
                    check(True, f"token valid: {who['name']} ({who['role']}) in {me['project']['name']}")

    state = installer.inspect(root)
    total = len(installer.HOOK_SPECS)
    installed = [f"{scope}: {len(events)}/{total} events" for scope, events in state.hook_events.items()]
    detail = f"({'; '.join(installed)})" if installed else "not installed"
    check(bool(installed), f"Claude Code hooks {detail}", "ensemble install")
    check(state.mcp_registered, "MCP server entry in .mcp.json", "ensemble install")
    if "project" in state.hook_events:
        check(
            shutil.which("ensemble") is not None,
            "`ensemble` on PATH (used by project-scope hooks)",
            "pip install ensemble-agents, or `ensemble install --scope local`",
        )
    return 1 if failures else 0


def dashboard(a: argparse.Namespace) -> int:
    import webbrowser  # noqa: PLC0415 (lazy: only this command opens a browser)

    cfg = require_project().cfg
    url = f"{cfg.server}/#project={cfg.project_id}&token={cfg.token}"
    out(url)
    if not a.no_open:
        webbrowser.open(url)
    return 0
