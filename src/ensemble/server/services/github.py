"""The Ensemble GitHub App: every pull request gets a check run (and, when it matters, one sticky
comment) listing teammates' claims, declared work and unmerged changes it collides with.

Pull requests are evaluated when GitHub reports them (opened, pushed to, reopened) and again whenever
the project's own state moves on (someone claims a file, a workspace reports new unmerged work): the
:meth:`GitHubService.refresh` sweep re-evaluates open pull requests whose project has new events.

A project opts in by linking its repository (setting ``github_repo``); the App must be installed on
that repository. The PR author is recognised through the branch: the member whose checkout is on the
PR's head branch.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from typing import Any

from ...paths import normalize_path
from ..github import GitHubError, GitHubGateway
from ..pulls import CHECK_NAME, check_output, comment_body, conclusion, pull_changes, review
from ..records import PullRecord
from ..settings import ProjectSettings
from .context import ServiceContext
from .workspaces import WorkspaceService

log = logging.getLogger("ensemble.github")

EVALUATED_ACTIONS = frozenset({"opened", "reopened", "synchronize", "ready_for_review", "edited"})


class GitHubService:
    def __init__(self, ctx: ServiceContext, workspaces: WorkspaceService, gateway: GitHubGateway | None) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.workspaces = workspaces
        self.gateway = gateway
        self._dirty: set[str] = set()
        self._lock = threading.Lock()
        workspaces.listeners.append(self._mark_dirty)

    @property
    def enabled(self) -> bool:
        return self.gateway is not None

    def linked_projects(self, repo: str) -> list[str]:
        """Projects whose ``github_repo`` setting names *repo* (case-insensitive, like GitHub)."""
        wanted = repo.lower()
        return [
            project_id
            for project_id, raw in self.store.projects.settings_by_id().items()
            if ProjectSettings.from_stored(raw).github_repo.lower() == wanted
        ]

    # ------------------------------------------------------------------ webhooks
    def on_event(self, event: str, payload: Mapping[str, Any]) -> list[tuple[str, str, int]]:
        """Record what a webhook says; returns the pull requests to evaluate, as ``(project, repo, number)``."""
        if event != "pull_request":
            return []
        pull = payload.get("pull_request")
        repository = payload.get("repository")
        if not isinstance(pull, Mapping) or not isinstance(repository, Mapping):
            return []
        repo = str(repository.get("full_name") or "")
        number = int(pull.get("number") or payload.get("number") or 0)
        action = str(payload.get("action") or "")
        installation = payload.get("installation")
        installation_id = installation.get("id") if isinstance(installation, Mapping) else None
        head, base = pull.get("head") or {}, pull.get("base") or {}
        targets: list[tuple[str, str, int]] = []
        for project_id in self.linked_projects(repo):
            values: dict[str, Any] = {
                "installation_id": installation_id,
                "title": str(pull.get("title") or "")[:300],
                "author": str((pull.get("user") or {}).get("login") or ""),
                "head_ref": str(head.get("ref") or ""),
                "head_sha": str(head.get("sha") or ""),
                "base_ref": str(base.get("ref") or ""),
                "state": "closed" if action == "closed" or pull.get("state") == "closed" else "open",
                "updated_at": self.ctx.now(),
            }
            self.store.github_pulls.upsert(project_id, repo, number, values)
            if values["state"] == "open" and action in EVALUATED_ACTIONS:
                targets.append((project_id, repo, number))
        return targets

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, project_id: str, repo: str, number: int) -> PullRecord | None:
        """Review one pull request against the team's work and publish the result on GitHub."""
        pull = self.store.github_pulls.get(project_id, repo, number)
        if pull is None or self.gateway is None or pull["installation_id"] is None:
            return pull
        installation = int(pull["installation_id"])
        gateway = self.gateway
        try:
            compared = gateway.compare(installation, repo, pull["base_ref"], pull["head_sha"])
            files = [f for f in compared.get("files", []) if isinstance(f, Mapping)]
            merge_base = str((compared.get("merge_base_commit") or {}).get("sha") or "")
            others = self.workspaces.recent(project_id)
            author_id = self._author(others, pull["head_ref"])
            shared_paths = sorted(
                {normalize_path(str(f.get("filename") or "")) for f in files}
                & {p for w in others if w["member_id"] != author_id for p in w["files"]}
            )
            base_blobs = (
                gateway.blob_ids(installation, repo, merge_base, shared_paths) if merge_base and shared_paths else {}
            )
            changes = pull_changes(files, base_blobs)
            findings = review(
                changes,
                author_id=author_id,
                head_ref=pull["head_ref"],
                claims=self.ctx.active_claims(project_id),
                intents=self.ctx.intents_with_status(project_id),
                workspaces=others,
            )
            verdict = conclusion(findings, self.ctx.settings(project_id).policy)
            check_run_id = self._publish_check(gateway, pull, installation, verdict, findings)
            comment_id = self._publish_comment(gateway, pull, installation, findings)
        except GitHubError as error:
            log.warning("evaluating %s#%d failed: %s", repo, number, error)
            return pull
        if findings != pull["findings"] or verdict != pull["conclusion"]:
            self.ctx.emit(
                project_id,
                "github.pull_reviewed",
                None,
                {"repo": repo, "number": number, "conclusion": verdict, "findings": len(findings)},
            )
        self.store.github_pulls.upsert(
            project_id,
            repo,
            number,
            {
                "conclusion": verdict,
                "findings": findings,
                "check_run_id": check_run_id,
                "check_sha": pull["head_sha"],
                "comment_id": comment_id,
                "evaluated_event": self.store.events.last_id(project_id),  # after our own event
                "updated_at": self.ctx.now(),
            },
        )
        return self.store.github_pulls.get(project_id, repo, number)

    def _mark_dirty(self, project_id: str) -> None:
        with self._lock:
            self._dirty.add(project_id)

    def refresh(self) -> int:
        """Re-evaluate open pull requests of projects whose state changed since their last evaluation:
        new events (claims, intents, sessions…) or reported/removed workspaces."""
        with self._lock:
            dirty, self._dirty = self._dirty, set()
        evaluated = 0
        for project_id in self.store.github_pulls.projects_with_open():
            latest = self.store.events.last_id(project_id)
            for pull in self.store.github_pulls.open_in(project_id):
                if project_id in dirty or pull["evaluated_event"] < latest:
                    self.evaluate(project_id, pull["repo"], pull["number"])
                    evaluated += 1
        return evaluated

    def _author(self, workspaces: list[Any], head_ref: str) -> str | None:
        for workspace in workspaces:  # most recently reported first
            if workspace["branch"] == head_ref:
                return str(workspace["member_id"])
        return None

    @staticmethod
    def _publish_check(
        gateway: GitHubGateway, pull: PullRecord, installation: int, verdict: str, findings: list[Any]
    ) -> int:
        """Keep this commit's check run current, or start one for a newly pushed commit."""
        body = {
            "name": CHECK_NAME,
            "head_sha": pull["head_sha"],
            "status": "completed",
            "conclusion": verdict,
            "output": check_output(findings, verdict),
        }
        if pull["check_run_id"] is not None and pull["check_sha"] == pull["head_sha"]:
            gateway.update_check_run(installation, pull["repo"], pull["check_run_id"], body)
            return pull["check_run_id"]
        return gateway.create_check_run(installation, pull["repo"], body)

    @staticmethod
    def _publish_comment(
        gateway: GitHubGateway, pull: PullRecord, installation: int, findings: list[Any]
    ) -> int | None:
        """One sticky comment: created when there is something to say, then kept current."""
        comment_id = pull["comment_id"]
        if comment_id is None:
            if not findings:
                return None
            return gateway.create_comment(installation, pull["repo"], pull["number"], comment_body(findings))
        if findings != pull["findings"]:
            gateway.update_comment(installation, pull["repo"], comment_id, comment_body(findings))
        return comment_id
