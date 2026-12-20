"""The Ensemble GitHub App: every pull request gets a check run (and, when it matters, one sticky
comment) listing teammates' claims, declared work and unmerged changes it collides with, the other open
pull requests it will conflict with, and, with a model judge, work elsewhere that it duplicates or
contradicts (open pull requests and everyone's work in progress, inferred included).

Pull requests are evaluated when GitHub reports them (opened, pushed to, reopened) and again whenever
the project's own state moves on (someone claims a file, a workspace reports new unmerged work): the
:meth:`GitHubService.refresh` sweep re-evaluates open pull requests whose project has new events.

A project opts in by linking its repository (setting ``github_repo``); the App must be installed on
that repository. The PR author is recognised through the branch: the member whose checkout is on the
PR's head branch, else the member who joined with the PR author's GitHub account.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections.abc import Mapping
from typing import Any

from ...paths import normalize_path
from ..github import GitHubError, GitHubGateway
from ..pulls import (
    CHECK_NAME,
    added_signatures,
    check_output,
    comment_body,
    conclusion,
    pull_changes,
    pull_intent,
    pull_workspace,
    review,
    semantic_findings,
)
from ..records import IntentRecord, PullFinding, PullRecord, WorkspaceRecord
from ..semantic import MAX_CANDIDATES, is_slow
from ..settings import ProjectSettings
from .context import ServiceContext
from .workspaces import WorkspaceService

log = logging.getLogger("ensemble.github")

EVALUATED_ACTIONS = frozenset({"opened", "reopened", "synchronize", "ready_for_review", "edited"})
MAX_BODY = 4000
MAX_VERDICTS = 2000


class GitHubService:
    def __init__(self, ctx: ServiceContext, workspaces: WorkspaceService, gateway: GitHubGateway | None) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.workspaces = workspaces
        self.gateway = gateway
        self._dirty: set[str] = set()
        self._lock = threading.Lock()
        self._verdicts: dict[str, list[PullFinding]] = {}  # what the judge said, by what it was shown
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
            if wanted in ProjectSettings.from_stored(raw).repos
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
                "body": str(pull.get("body") or "")[:MAX_BODY],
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
            prefix = self._prefix(project_id, repo)
            files = [_prefixed(f, prefix) for f in compared.get("files", []) if isinstance(f, Mapping)]
            merge_base = str((compared.get("merge_base_commit") or {}).get("sha") or "")
            others = self.workspaces.recent(project_id)
            author_id = self._author(project_id, others, pull)
            branches = {w["branch"] for w in others}
            pulls = [  # other open PRs; a branch a teammate's checkout reports is that checkout, fresher
                p
                for p in self.store.github_pulls.open_in(project_id)
                if p["repo"] == repo and p["number"] != number and p["head_ref"] not in branches
            ]
            compared_with = [*others, *(pull_workspace(p) for p in pulls if p["changes"])]
            changed = {normalize_path(str(f.get("filename") or "")) for f in files}
            shared_paths = sorted(
                changed
                & {
                    p
                    for w in compared_with
                    if w["member_id"] != author_id and w["branch"] != pull["head_ref"]
                    for p in w["files"]
                }
            )
            base_blobs = (
                {
                    prefix + path: blob
                    for path, blob in gateway.blob_ids(
                        installation, repo, merge_base, [p.removeprefix(prefix) for p in shared_paths]
                    ).items()
                }
                if merge_base and shared_paths
                else {}
            )
            changes = pull_changes(files, base_blobs)
            signatures = added_signatures(files)
            findings = review(
                changes,
                author_id=author_id,
                head_ref=pull["head_ref"],
                claims=self.ctx.active_claims(project_id),
                intents=self.ctx.declared_intents(project_id),
                workspaces=compared_with,
            )
            findings += self._semantic(
                project_id, {**pull, "changes": changes, "signatures": signatures}, author_id, pulls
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
                "changes": changes,
                "signatures": signatures,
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

    def _prefix(self, project_id: str, repo: str) -> str:
        """``name/`` when the project spans several repositories and names this one, else ``""``."""
        _, prefix = self.ctx.settings(project_id).repos.get(repo.lower(), (repo, ""))
        return f"{prefix}/" if prefix else ""

    def _author(self, project_id: str, workspaces: list[WorkspaceRecord], pull: PullRecord) -> str | None:
        for workspace in workspaces:  # most recently reported first
            if workspace["branch"] == pull["head_ref"]:
                return str(workspace["member_id"])
        if pull["author"]:
            return self.store.github_identities.member_by_login(project_id, pull["author"])
        return None

    def _semantic(
        self, project_id: str, pull: PullRecord, author_id: str | None, pulls: list[PullRecord]
    ) -> list[PullFinding]:
        """Work elsewhere this pull request duplicates or contradicts, as a model judge sees it.

        Only with a model (the word-overlap fallback is too noisy for a PR comment). Verdicts are kept by
        what the judge was shown, so the periodic re-review asks again only when something changed.
        """
        if not is_slow(self.ctx.judge):
            return []
        member = self.store.members.get(author_id) if author_id else None
        mine = pull_intent(pull, member["name"] if member else None)
        others: list[IntentRecord] = [
            i for i in self.ctx.intents_with_status(project_id) if i["member_id"] != author_id
        ]
        others += [pull_intent(p) for p in pulls if p["changes"]]
        others = others[:MAX_CANDIDATES]
        if not others:
            return []
        key = hashlib.sha256(
            json.dumps([_shape(mine), [_shape(o) for o in others]], sort_keys=True, default=str).encode()
        ).hexdigest()
        with self._lock:
            known = self._verdicts.get(key)
        if known is not None:
            return known
        found = semantic_findings(self.ctx.judge(mine, others), others)
        with self._lock:
            if len(self._verdicts) > MAX_VERDICTS:
                self._verdicts.clear()
            self._verdicts[key] = found
        return found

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


def _shape(intent: IntentRecord) -> list[Any]:
    return [
        intent["id"],
        intent["title"],
        intent["description"],
        intent["scope"],
        intent["signatures"],
        intent["status"],
    ]


def _prefixed(entry: Mapping[str, Any], prefix: str) -> Mapping[str, Any]:
    """A compare-API file entry with its paths as the project knows them."""
    if not prefix:
        return entry
    out = dict(entry)
    for key in ("filename", "previous_filename"):
        if out.get(key):
            out[key] = prefix + str(out[key])
    return out
