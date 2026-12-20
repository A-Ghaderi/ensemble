"""Projects, membership and authentication."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from ...domain import BROADCAST_RECIPIENT, POLICIES, Policy, Role
from ..errors import Conflict, InvalidInput, NotFound, PermissionDenied, Unauthorized, Unavailable
from ..github import GitHubError
from ..github_users import GitHubUsers
from ..records import CreateProjectResult, JoinResult, MemberRecord, ProjectRecord, RevokeResult
from ..settings import ProjectSettings, allowed_logins
from ..tokens import hash_secret, new_id, new_join_code, new_token, secret_matches
from .context import ServiceContext

MEMBER_NAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,38}$")
_NAME_RULE: Final = "member name must be 1-39 chars of letters, digits, '_', '.', '-' (and not 'all')"


class ProjectService:
    def __init__(self, ctx: ServiceContext, github_users: GitHubUsers | None = None) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.github_users = github_users

    # ------------------------------------------------------------------ projects

    def create(self, name: str, policy: Policy = "guarded", admin_name: str | None = None) -> CreateProjectResult:
        """A new project and its join code, plus (optionally) its first admin and their token."""
        name = (name or "").strip()
        if not name:
            raise InvalidInput("project name required")
        if policy not in POLICIES:
            raise InvalidInput(f"policy must be one of {', '.join(POLICIES)}")
        project_id = new_id("prj")
        join_code = new_join_code()
        with self.store.transaction():
            self.store.projects.insert(
                id=project_id,
                name=name,
                join_code_hash=hash_secret(join_code),
                settings=ProjectSettings(policy=policy),
                created_at=self.ctx.now(),
            )
            result: CreateProjectResult = {"project": self.get(project_id), "join_code": join_code}
            if admin_name:
                member, token = self._add_member(project_id, admin_name, "admin")
                result["admin_member"] = member
                result["admin_token"] = token
        self.ctx.emit(project_id, "project.created", None, {"name": name})
        return result

    def get(self, project_id: str) -> ProjectRecord:
        project = self.store.projects.get(project_id)
        if project is None:
            raise NotFound("project not found")
        return project

    def rotate_join_code(self, project_id: str) -> str:
        """Invalidate the current join code and return a new one. Existing members are unaffected."""
        self.get(project_id)
        code = new_join_code()
        self.store.projects.set_join_code_hash(project_id, hash_secret(code))
        return code

    def update_settings(self, actor: MemberRecord, changes: Mapping[str, object]) -> ProjectRecord:
        if actor["role"] != "admin":
            raise PermissionDenied("admin role required")
        project_id = actor["project_id"]
        settings = self.ctx.settings(project_id).with_changes(changes)
        self.store.projects.set_settings(project_id, settings)
        applied = {k: v for k, v in changes.items() if v is not None}
        self.ctx.emit(project_id, "project.settings", actor["name"], {"changes": applied})
        return self.get(project_id)

    # ------------------------------------------------------------------ members

    def join(self, project_id: str, join_code: str, name: str) -> JoinResult:
        stored = self.store.projects.join_code_hash(project_id)
        if stored is None or not secret_matches((join_code or "").strip(), stored):
            raise PermissionDenied("invalid project or join code")
        with self.store.transaction():
            member, token = self._add_member(project_id, name, "member")
        self.ctx.emit(project_id, "member.joined", member["name"], {})
        return {"member": member, "token": token, "project": self.get(project_id)}

    def github_join(self, project_id: str, access_token: str, name: str | None = None) -> JoinResult:
        """Join (or come back) with a GitHub user token from ``ensemble login``, if the project lets that
        account in (setting ``github_allow``). Coming back on another machine issues a new token, and the
        old one stops working (one token per member)."""
        if self.github_users is None:
            raise NotFound("this server has no GitHub login (ENSEMBLE_GITHUB_CLIENT_ID is not set)")
        settings = self.ctx.settings(project_id)
        if not settings.github_allow:
            raise PermissionDenied(
                "this project takes join codes only; an admin can allow GitHub logins with "
                "`ensemble settings --github-allow collaborators` (or a list of GitHub logins)"
            )
        try:
            user = self.github_users.user(access_token)
        except GitHubError as error:
            raise Unauthorized(f"GitHub did not accept the login ({error.status})") from None
        known = self.store.github_identities.member_id(project_id, user.id)
        if known is not None and not self.store.members.is_revoked(known):
            token = new_token()
            with self.store.transaction():
                self.store.members.set_token_hash(known, hash_secret(token))
                self.store.github_identities.update_login(project_id, user.id, user.login)
            member = self._member(known)
            self.ctx.emit(project_id, "member.token_rotated", member["name"], {"via": "github"})
            return {"member": member, "token": token, "project": self.get(project_id)}
        if known is not None:
            raise PermissionDenied("this GitHub account's member was revoked; ask an admin")
        logins, collaborators = allowed_logins(settings.github_allow)
        allowed = user.login.lower() in logins
        repos = [name for name, _ in settings.repos.values()]
        for repo in repos if collaborators else []:
            if allowed:
                break
            try:
                allowed = self.github_users.can_push(access_token, repo)
            except GitHubError as error:
                raise Unavailable(f"could not ask GitHub about {repo} ({error.status})") from None
        if not allowed:
            where = f" or a collaborator on {' or '.join(repos)}" if collaborators and repos else ""
            raise PermissionDenied(f"GitHub user {user.login} is not on this project's list{where}")
        with self.store.transaction():
            member, token = self._add_member(project_id, (name or user.login).strip(), "member")
            self.store.github_identities.link(project_id, user.id, user.login, member["id"], self.ctx.now())
        self.ctx.emit(project_id, "member.joined", member["name"], {"via": "github", "login": user.login})
        return {"member": member, "token": token, "project": self.get(project_id)}

    def authenticate(self, project_id: str, token: str) -> MemberRecord:
        """The member a bearer token belongs to; tokens are only valid in their own project."""
        if not token:
            raise Unauthorized("missing bearer token")
        member = self.store.members.by_token_hash(hash_secret(token))
        if member is None or member["project_id"] != project_id:
            raise Unauthorized("invalid token for this project")
        return member

    def rotate_join_code_as(self, actor: MemberRecord) -> str:
        """Project admins can rotate the join code too (the server admin can, via the admin API)."""
        if actor["role"] != "admin":
            raise PermissionDenied("admin role required")
        code = self.rotate_join_code(actor["project_id"])
        self.ctx.emit(actor["project_id"], "project.settings", actor["name"], {"join_code": "rotated"})
        return code

    def rotate_token(self, actor: MemberRecord) -> str:
        """A fresh token for *actor*; the one they used to ask stops working at once."""
        token = new_token()
        self.store.members.set_token_hash(actor["id"], hash_secret(token))
        self.ctx.emit(actor["project_id"], "member.token_rotated", actor["name"], {})
        return token

    def revoke(self, actor: MemberRecord, name: str) -> RevokeResult:
        """Lock a member out (admins): token dead, sessions ended, claims released, intents paused.

        Their name stays taken, so nobody can rejoin as them. Rotate the join code too if they knew it.
        """
        if actor["role"] != "admin":
            raise PermissionDenied("admin role required")
        project_id = actor["project_id"]
        member = self.store.members.by_name(project_id, name.strip().lstrip("@"))
        if member is None or self.store.members.is_revoked(member["id"]):
            raise NotFound(f"no member named '{name}'")
        if member["id"] == actor["id"]:
            raise InvalidInput("you can't revoke yourself; ask another admin")
        now = self.ctx.now()
        with self.store.transaction():
            self.store.members.revoke(member["id"], hash_secret(new_token()), now)
            ended = self.store.sessions.end_for_member(member["id"], now)
            released = self.store.claims.release_for_member(member["id"], now)
            paused = self.store.intents.pause_active_for_member(member["id"], now)
        self.ctx.emit(
            project_id,
            "member.revoked",
            actor["name"],
            {"member": member["name"], "ended_sessions": ended, "released_claims": released},
        )
        return {"member": member, "ended_sessions": ended, "released_claims": released, "paused_intents": paused}

    def member_by_token_hash(self, project_id: str, token_hash: str) -> MemberRecord:
        """Like :meth:`authenticate`, for a token already hashed (stream tickets keep only the hash)."""
        member = self.store.members.by_token_hash(token_hash)
        if member is None or member["project_id"] != project_id:
            raise Unauthorized("invalid token for this project")
        return member

    def credential_current(self, project_id: str, token_hash: str) -> bool:
        """Whether a token (by hash) still authenticates in *project_id*: false once rotated or revoked."""
        member = self.store.members.by_token_hash(token_hash)
        return member is not None and member["project_id"] == project_id

    def members(self, project_id: str) -> list[MemberRecord]:
        return self.store.members.in_project(project_id)

    def _add_member(self, project_id: str, name: str, role: Role) -> tuple[MemberRecord, str]:
        name = (name or "").strip()
        if not MEMBER_NAME.match(name) or name.lower() == BROADCAST_RECIPIENT:
            raise InvalidInput(_NAME_RULE)
        if self.store.members.by_name(project_id, name) is not None:
            raise Conflict(f"member '{name}' already exists in this project")
        token = new_token()
        member_id = new_id("mem")
        self.store.members.insert(
            id=member_id,
            project_id=project_id,
            name=name,
            token_hash=hash_secret(token),
            role=role,
            created_at=self.ctx.now(),
        )
        return self._member(member_id), token

    def _member(self, member_id: str) -> MemberRecord:
        member = self.store.members.get(member_id)
        if member is None:
            raise NotFound("member not found")
        return member
