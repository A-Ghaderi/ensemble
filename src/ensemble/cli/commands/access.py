"""Access control: rotate your own token, revoke a teammate's."""

from __future__ import annotations

import argparse

from ..context import require_project, store_credentials
from ..output import OK, dump_json, out, style
from . import Registry


def register(r: Registry) -> None:
    p = r.add("token", token, "rotate your token (the current one stops working at once)", json=True)
    p.add_argument("action", choices=("rotate",))
    p = r.add("join-code", join_code, "admins: rotate the project's join code", json=True)
    p.add_argument("action", choices=("rotate",))
    p = r.add("revoke", revoke, "admins: lock a member out now (sessions end, claims released)", json=True)
    p.add_argument("name", help="the member to revoke")


def token(a: argparse.Namespace) -> int:
    project = require_project()
    fresh = project.client.rotate_token()["token"]
    # Saved before anything else can fail: the old token is already dead on the server.
    store_credentials(project.cfg.server, project.cfg.project_id, fresh, project.cfg.member)
    if a.json:
        dump_json({"rotated": True})
        return 0
    out(f"{OK} token rotated and saved; the old one no longer works")
    out("  Running daemons pick it up on restart: ensemble daemon restart")
    return 0


def revoke(a: argparse.Namespace) -> int:
    result = require_project().client.revoke(a.name)
    if a.json:
        dump_json(result)
        return 0
    name = result["member"]["name"]
    out(
        f"{OK} revoked {style.bold(name)}: {result['ended_sessions']} session(s) ended, "
        f"{result['released_claims']} claim(s) released, {result['paused_intents']} intent(s) paused"
    )
    out("  If they knew the join code, rotate it too: ensemble join-code rotate")
    return 0


def join_code(a: argparse.Namespace) -> int:
    project = require_project()
    code = project.client.rotate_join_code()["join_code"]
    from .quickstart import forget_or_update_join  # noqa: PLC0415 (only this command needs it)

    forget_or_update_join(project.cfg.project_id or "", project.cfg.server or "", code)
    if a.json:
        dump_json({"join_code": code})
        return 0
    out(f"{OK} new join code: {style.bold(code)}  (the old one no longer works)")
    return 0
