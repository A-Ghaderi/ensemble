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
from ensemble.server.pulls import COMMENT_MARKER, added_signatures, comment_body, conclusion, hunk_symbols
from ensemble.server.services import Ensemble
from ensemble.server.storage import Database

ADM = "adm"
SECRET = "webhook-secret"
REPO = "acme/shop"
INSTALLATION = 77


class FakeGitHub:
    """Implements GitHubGateway in memory: compare results are set by the test, writes are recorded."""

    def __init__(self) -> None:
        self.files: list[dict[str, Any]] = []
        self.by_head: dict[str, list[dict[str, Any]]] = {}  # per head commit, else `files`
        self.blobs: dict[str, str] = {}
        self.checks: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, str] = {}
        self.calls: list[str] = []
        self._ids = itertools.count(1000)

    def compare(self, installation_id: int, repo: str, base: str, head: str) -> dict[str, Any]:
        assert installation_id == INSTALLATION
        assert repo in (REPO, "acme/web")
        self.calls.append(f"compare {base}...{head}")
        return {"merge_base_commit": {"sha": "mergebase"}, "files": self.by_head.get(head, self.files)}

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


def pull_event(
    action: str = "opened",
    sha: str = "head1",
    number: int = 7,
    repo: str = REPO,
    *,
    ref: str = "aref/vat",
    title: str = "Add VAT",
    login: str = "aref-gh",
    body: str = "",
) -> dict[str, Any]:
    return {
        "action": action,
        "number": number,
        "installation": {"id": INSTALLATION},
        "repository": {"full_name": repo},
        "pull_request": {
            "number": number,
            "title": title,
            "body": body,
            "state": "closed" if action == "closed" else "open",
            "user": {"login": login},
            "head": {"ref": ref, "sha": sha},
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


def test_open_pull_requests_are_compared_with_each_other(setup, github):
    """Nobody's checkout reports either branch (say, an outside contributor): the PRs still meet."""
    client, _, _, app = setup
    github.by_head = {
        "head1": [{"filename": "billing/tax.py", "status": "modified", "patch": TAX_PATCH, "sha": "n1"}],
        "other1": [{"filename": "billing/tax.py", "status": "modified", "patch": TAX_PATCH, "sha": "n2"}],
    }
    github.blobs = {"billing/tax.py": "b1"}
    deliver(client, "pull_request", pull_event())
    assert github.comments == {}  # alone: nothing to say
    deliver(client, "pull_request", pull_event(sha="other1", number=8, ref="kim/tax", login="kim", title="Tax 21%"))
    (comment,) = github.comments.values()
    assert "PR #7 (@\u200baref-gh)" in comment  # named, but no notification for the mention
    assert "billing/tax.py" in comment
    assert app.state.ensemble.github.refresh() >= 1  # #7 hears about #8 on the next sweep
    assert sum("PR #8 (@\u200bkim)" in c for c in github.comments.values()) == 1


class SlowJudge:
    """A model judge stand-in: says the PR duplicates whatever has "tax" in its title."""

    slow = True

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, intent, others):
        self.calls += 1
        return [
            {"intent_id": o["id"], "severity": "high", "reason": "Both change how tax is rounded.", "source": "claude"}
            for o in others
            if "tax" in o["title"].lower()
        ]


def test_the_judge_names_duplicated_work_but_never_blocks_a_merge(tmp_path, github):
    judge = SlowJudge()
    service = Ensemble(Database(str(tmp_path / "j.db")), judge=judge, github=github, background=lambda task: task())
    app = create_app(admin_token=ADM, service=service, github_webhook_secret=SECRET)
    with TestClient(app) as client:
        out = client.post("/api/v1/admin/projects", json={"name": "shop", "admin_name": "aref"}, headers=H(ADM)).json()
        pid, aref = out["project"]["id"], out["admin_token"]
        sara = client.post("/api/v1/join", json={"project_id": pid, "join_code": out["join_code"], "name": "sara"})
        client.patch(f"/api/v1/p/{pid}/settings", json={"github_repo": REPO, "policy": "strict"}, headers=H(aref))
        r = client.post(
            f"/api/v1/p/{pid}/intents",
            json={"title": "Round tax to cents", "scope": ["billing/rounding.py"]},
            headers=H(sara.json()["token"]),
        )
        assert r.status_code == 200, r.text
        github.files = [{"filename": "billing/vat.py", "status": "added", "sha": "n1"}]
        deliver(client, "pull_request", pull_event(body="Adds VAT rounding"))
        (check,) = github.checks.values()
        assert check["conclusion"] == "neutral"  # high, but a model's verdict: informative only
        (comment,) = github.comments.values()
        assert 'Similar or conflicting work: sara\'s "Round tax to cents". Both change how tax is rounded.' in comment
        assert "| — | sara |" in comment
        calls = judge.calls
        client.post(f"/api/v1/p/{pid}/decisions", json={"title": "Unrelated"}, headers=H(aref))
        service.github.refresh()
        assert judge.calls == calls  # re-reviewed, but the judge saw nothing new: not asked again


def test_a_member_who_joined_with_github_is_the_author_of_their_pull_requests(setup, github):
    client, pid, tokens, app = setup
    store = app.state.ensemble.store
    sara = store.members.by_name(pid, "sara")
    store.github_identities.link(pid, 5, "Sara-GH", sara["id"], 0.0)
    client.post(f"/api/v1/p/{pid}/claims", json={"patterns": ["billing/**"]}, headers=H(tokens["sara"]))
    github.files = [{"filename": "billing/tax.py", "status": "modified", "patch": TAX_PATCH, "sha": "n1"}]
    deliver(client, "pull_request", pull_event(login="sara-gh", ref="sara/tax"))
    (check,) = github.checks.values()
    assert check["conclusion"] == "success"  # her own claim doesn't count against her PR


def test_pull_request_diffs_yield_functions_and_signatures():
    patch = "@@ -1,3 +1,6 @@ def compute_tax(amount):\n a\n+def round_tax(x: float) -> float:\n+    return x\n b"
    assert hunk_symbols(patch) == ["compute_tax", "round_tax"]
    assert added_signatures([{"filename": "t.py", "patch": patch}]) == ["def round_tax(x: float) -> float"]


def test_comment_cells_cannot_mention_people_or_break_the_table():
    finding = {"path": "", "kind": "semantic", "severity": "high", "member": "x", "message": "cc @team | a\nb"}
    body = comment_body([finding])  # type: ignore[list-item]
    assert "cc @\u200bteam \\| a b |" in body
    assert conclusion([finding], "strict") == "neutral"  # type: ignore[list-item]


def test_a_project_of_several_repositories_reviews_each_with_its_own_paths(setup, github):
    client, pid, tokens, _ = setup
    bad = client.patch(f"/api/v1/p/{pid}/settings", json={"github_repo": "acme/shop:a/b"}, headers=H(tokens["aref"]))
    assert bad.status_code == 422
    r = client.patch(
        f"/api/v1/p/{pid}/settings", json={"github_repo": "acme/shop:backend,acme/web:web"}, headers=H(tokens["aref"])
    )
    assert r.json()["settings"]["github_repo"] == "acme/shop:backend, acme/web:web"
    client.post(
        f"/api/v1/p/{pid}/claims",
        json={"patterns": ["web/src/app.ts"], "mode": "exclusive", "reason": "redesign"},
        headers=H(tokens["sara"]),
    )
    github.files = [{"filename": "src/app.ts", "status": "modified", "patch": TAX_PATCH, "sha": "n1"}]
    deliver(client, "pull_request", pull_event(repo="acme/web"))  # the web repo's src/app.ts: claimed
    deliver(client, "pull_request", pull_event(repo=REPO, number=9))  # the backend's src/app.ts: not
    by_number = {c["output"]["summary"].count("redesign"): c["conclusion"] for c in github.checks.values()}
    assert by_number == {1: "neutral", 0: "success"}
    (comment,) = github.comments.values()
    assert "`web/src/app.ts`" in comment
