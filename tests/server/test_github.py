"""The GitHub App end to end over HTTP, against a fake GitHub that records what the App does."""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ensemble.server.app import create_app
from ensemble.server.pulls import COMMENT_MARKER

ADM = "adm"
SECRET = "webhook-secret"
REPO = "acme/shop"
INSTALLATION = 77


class FakeGitHub:
    """Implements GitHubGateway in memory: compare results are set by the test, writes are recorded."""

    def __init__(self) -> None:
        self.files: list[dict[str, Any]] = []
        self.blobs: dict[str, str] = {}
        self.checks: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, str] = {}
        self.calls: list[str] = []
        self._ids = itertools.count(1000)

    def compare(self, installation_id: int, repo: str, base: str, head: str) -> dict[str, Any]:
        assert (installation_id, repo) == (INSTALLATION, REPO)
        self.calls.append(f"compare {base}...{head}")
        return {"merge_base_commit": {"sha": "mergebase"}, "files": self.files}

    def blob_ids(self, installation_id: int, repo: str, commit: str, paths: list[str]) -> dict[str, str]:
        self.calls.append(f"blobs {commit} {','.join(paths)}")
        return {p: self.blobs[p] for p in paths if p in self.blobs}

    def create_check_run(self, installation_id: int, repo: str, body: dict[str, Any]) -> int:
        check_id = next(self._ids)
        self.checks[check_id] = body
        self.calls.append(f"create check {check_id} {body['conclusion']}")
        return check_id

    def update_check_run(self, installation_id: int, repo: str, check_run_id: int, body: dict[str, Any]) -> None:
        self.checks[check_run_id] = body
        self.calls.append(f"update check {check_run_id} {body['conclusion']}")

    def create_comment(self, installation_id: int, repo: str, number: int, body: str) -> int:
        comment_id = next(self._ids)
        self.comments[comment_id] = body
        self.calls.append(f"create comment {comment_id}")
        return comment_id

    def update_comment(self, installation_id: int, repo: str, comment_id: int, body: str) -> None:
        self.comments[comment_id] = body
        self.calls.append(f"update comment {comment_id}")


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def setup(tmp_path, github):
    app = create_app(db_path=str(tmp_path / "gh.db"), admin_token=ADM, github=github, github_webhook_secret=SECRET)
    with TestClient(app) as client:
        out = client.post("/api/v1/admin/projects", json={"name": "shop", "admin_name": "aref"}, headers=H(ADM)).json()
        pid = out["project"]["id"]
        tokens = {"aref": out["admin_token"]}
        sara = client.post("/api/v1/join", json={"project_id": pid, "join_code": out["join_code"], "name": "sara"})
        tokens["sara"] = sara.json()["token"]
        r = client.patch(f"/api/v1/p/{pid}/settings", json={"github_repo": REPO}, headers=H(tokens["aref"]))
        assert r.status_code == 200, r.text
        yield client, pid, tokens, app


def H(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def deliver(client: TestClient, event: str, payload: dict[str, Any], secret: str = SECRET) -> Any:
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/v1/github/webhook",
        content=body,
        headers={"X-GitHub-Event": event, "X-Hub-Signature-256": signature, "Content-Type": "application/json"},
    )


def pull_event(action: str = "opened", sha: str = "head1", number: int = 7, repo: str = REPO) -> dict[str, Any]:
    return {
        "action": action,
        "number": number,
        "installation": {"id": INSTALLATION},
        "repository": {"full_name": repo},
        "pull_request": {
            "number": number,
            "title": "Add VAT",
            "state": "closed" if action == "closed" else "open",
            "user": {"login": "aref-gh"},
            "head": {"ref": "aref/vat", "sha": sha},
            "base": {"ref": "main"},
        },
    }


TAX_PATCH = "@@ -8,5 +8,5 @@ def compute_tax(amount):\n a\n b\n-rate = 0.2\n+rate = 0.21\n c\n d"


def report(client, pid, token, key, branch, files):
    r = client.put(f"/api/v1/p/{pid}/workspaces/{key}", json={"branch": branch, "files": files}, headers=H(token))
    assert r.status_code == 200, r.text


def test_webhook_requires_configuration_and_a_valid_signature(tmp_path):
    plain = create_app(db_path=str(tmp_path / "plain.db"), admin_token=ADM)
    with TestClient(plain) as client:
        assert deliver(client, "ping", {}).status_code == 404  # not configured: the endpoint doesn't exist


def test_bad_signatures_are_refused_and_pings_answered(setup):
    client, *_ = setup
    assert deliver(client, "ping", {"zen": "hi"}, secret="wrong").status_code == 401
    assert deliver(client, "ping", {"zen": "hi"}).json() == {"ok": True, "pong": True}
    assert deliver(client, "issues", {"action": "opened"}).json() == {"ok": True, "evaluating": []}


def test_pull_request_is_reviewed_against_teammates_unmerged_work(setup, github):
    client, pid, tokens, _ = setup
    # sara's checkout has unmerged changes to the same lines; aref's own checkout is the PR's branch
    report(client, pid, tokens["sara"], "sara-laptop", "sara/tax", {
        "billing/tax.py": {"status": "modified", "ranges": [[10, 11]], "symbols": ["compute_tax"], "base_blob": "b1"},
    })  # fmt: skip
    report(client, pid, tokens["aref"], "aref-laptop", "aref/vat", {
        "billing/tax.py": {"status": "modified", "ranges": [[10, 11]], "base_blob": "b1"},
    })  # fmt: skip
    github.files = [{"filename": "billing/tax.py", "status": "modified", "patch": TAX_PATCH, "sha": "n1"}]
    github.blobs = {"billing/tax.py": "b1"}

    r = deliver(client, "pull_request", pull_event())
    assert r.json() == {"ok": True, "evaluating": [f"{REPO}#7"]}
    (check,) = github.checks.values()
    assert check["conclusion"] == "neutral"  # guarded policy: informative, never blocking
    assert check["head_sha"] == "head1"
    assert check["output"]["title"] == "1 overlap with the team's work (1 high)"
    assert "sara" in check["output"]["summary"]
    assert "aref" not in check["output"]["summary"]  # the author's own checkout is the PR itself
    (comment,) = github.comments.values()
    assert comment.startswith(COMMENT_MARKER)
    assert "billing/tax.py" in comment
    assert github.calls[:2] == ["compare main...head1", "blobs mergebase billing/tax.py"]

    # the dashboard's feed hears about it
    events = client.get(f"/api/v1/p/{pid}/events", headers=H(tokens["aref"])).json()
    assert any(e["type"] == "github.pull_reviewed" for e in events)


def test_review_follows_the_teams_work_and_new_pushes(setup, github):
    client, pid, tokens, app = setup
    ensemble = app.state.ensemble
    github.files = [{"filename": "billing/tax.py", "status": "modified", "patch": TAX_PATCH, "sha": "n1"}]
    github.blobs = {"billing/tax.py": "b1"}
    deliver(client, "pull_request", pull_event())
    (check_id,) = github.checks
    assert github.checks[check_id]["conclusion"] == "success"
    assert github.comments == {}  # nothing to say: no comment

    # sara starts overlapping work: the next sweep re-reviews and comments
    report(client, pid, tokens["sara"], "sara-laptop", "sara/tax", {
        "billing/tax.py": {"status": "modified", "ranges": [[9, 11]], "base_blob": "b1"},
    })  # fmt: skip
    assert ensemble.github.refresh() == 1
    assert github.checks[check_id]["conclusion"] == "neutral"  # same commit: the same check run, updated
    (comment_id,) = github.comments
    assert ensemble.github.refresh() == 0  # nothing changed since

    # sara's work is gone (merged elsewhere, or reverted): resolved, in place
    r = client.delete(f"/api/v1/p/{pid}/workspaces/sara-laptop", headers=H(tokens["sara"]))
    assert r.status_code == 200
    assert ensemble.github.refresh() == 1
    assert github.checks[check_id]["conclusion"] == "success"
    assert "resolved" in github.comments[comment_id]

    # a new push gets its own check run; closing the PR stops the reviews
    deliver(client, "pull_request", pull_event("synchronize", sha="head2"))
    assert len(github.checks) == 2
    deliver(client, "pull_request", pull_event("closed", sha="head2"))
    client.post(f"/api/v1/p/{pid}/decisions", json={"title": "Something new"}, headers=H(tokens["aref"]))
    assert ensemble.github.refresh() == 0


def test_strict_projects_fail_the_check_on_an_exclusive_claim(setup, github):
    client, pid, tokens, _ = setup
    client.patch(f"/api/v1/p/{pid}/settings", json={"policy": "strict"}, headers=H(tokens["aref"]))
    r = client.post(
        f"/api/v1/p/{pid}/claims",
        json={"patterns": ["billing/**"], "mode": "exclusive", "reason": "tax rewrite"},
        headers=H(tokens["sara"]),
    )
    assert r.status_code == 200, r.text
    github.files = [{"filename": "billing/tax.py", "status": "modified", "patch": TAX_PATCH, "sha": "n1"}]
    deliver(client, "pull_request", pull_event())
    (check,) = github.checks.values()
    assert check["conclusion"] == "failure"
    assert "tax rewrite" in check["output"]["summary"]


def test_unlinked_repositories_are_ignored(setup, github):
    client, *_ = setup
    assert deliver(client, "pull_request", pull_event(repo="acme/other")).json()["evaluating"] == []
    assert github.calls == []


def test_github_repo_setting_is_validated(setup):
    client, pid, tokens, _ = setup
    bad = client.patch(f"/api/v1/p/{pid}/settings", json={"github_repo": "not a repo"}, headers=H(tokens["aref"]))
    assert bad.status_code == 422
    ok = client.patch(f"/api/v1/p/{pid}/settings", json={"github_repo": ""}, headers=H(tokens["aref"]))
    assert ok.json()["settings"]["github_repo"] == ""
