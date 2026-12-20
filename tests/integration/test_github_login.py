"""``ensemble login``: joining with a GitHub account through the device flow, against a fake GitHub."""

from __future__ import annotations

import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

import pytest

from ensemble.client import ApiError, Client, load_config
from ensemble.server.errors import NotFound, PermissionDenied, Unauthorized
from ensemble.server.github import GitHubError
from ensemble.server.github_users import GitHubUser
from ensemble.server.services import Ensemble
from support.live_team import ENV_VARS, Member, make_repo, make_team, running_server

USERS = {"tok-sara": (101, "sara-gh"), "tok-mike": (102, "mike-gh"), "tok-eve": (103, "eve-gh")}
PUSHERS = {"tok-mike"}  # collaborators of acme/shop


class FakeGitHub(BaseHTTPRequestHandler):
    approve_as = "tok-sara"
    polls = 0

    def log_message(self, *args: Any) -> None:
        pass

    def _send(self, status: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        assert form["client_id"] == ["Iv1.test"]
        if self.path == "/login/device/code":
            self._send(
                200,
                {
                    "device_code": "dev",
                    "user_code": "WDJB-MJHT",
                    "verification_uri": "https://gh/device",
                    "interval": 0,
                    "expires_in": 60,
                },
            )
        elif self.path == "/login/oauth/access_token":
            FakeGitHub.polls += 1
            if FakeGitHub.polls % 2:  # every other poll: not approved yet
                self._send(200, {"error": "authorization_pending"})
            else:
                self._send(200, {"access_token": FakeGitHub.approve_as, "token_type": "bearer"})
        else:
            self._send(404, {})

    def do_GET(self) -> None:
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in USERS:
            self._send(401, {"message": "Bad credentials"})
        elif self.path == "/user":
            gid, login = USERS[token]
            self._send(200, {"id": gid, "login": login})
        elif self.path == "/repos/acme/shop":
            self._send(200, {"full_name": "acme/shop", "permissions": {"push": token in PUSHERS, "pull": True}})
        else:
            self._send(404, {})


@pytest.fixture(scope="module")
def github():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitHub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def server(tmp_path_factory, github):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ENSEMBLE_GITHUB_CLIENT_ID", "Iv1.test")
        mp.setenv("ENSEMBLE_GITHUB_API", github)
        mp.setenv("ENSEMBLE_GITHUB_WEB", github)
        with running_server(tmp_path_factory.mktemp("db") / "ensemble.db") as url:
            yield url


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("webbrowser.open", lambda url: True)


@pytest.fixture
def team(server, tmp_path, monkeypatch, capsys):
    return make_team(server, tmp_path, monkeypatch, capsys)


def newcomer(alice: Member, tmp_path, name: str) -> Member:
    """A clone of alice's repo (with its committed .ensemble/config.json) on a machine with no credentials."""
    member = Member(name, make_repo(tmp_path / f"{name}-repo"), tmp_path / f"{name}-home", alice.mp)
    shutil.copytree(alice.repo / ".ensemble", member.repo / ".ensemble")
    return member


def test_a_listed_github_user_joins_without_a_code_and_comes_back_on_another_machine(team, tmp_path, capsys):
    alice, _, _ = team
    assert alice.cli("settings", "--github-allow", "sara-gh") == 0
    FakeGitHub.approve_as = "tok-sara"
    sara = newcomer(alice, tmp_path, "sara")
    assert sara.cli("login", "--no-browser") == 0
    out = capsys.readouterr().out
    assert "WDJB-MJHT" in out
    assert "as sara-gh" in out
    first = load_config(str(sara.repo))
    assert first.complete
    assert Client.from_config(first).me()["member"]["name"] == "sara-gh"

    laptop = newcomer(alice, tmp_path, "sara-laptop")
    assert laptop.cli("login", "--no-browser", "--name", "ignored-when-known") == 0
    second = load_config(str(laptop.repo))
    assert Client.from_config(second).me()["member"]["name"] == "sara-gh"  # the same member
    with pytest.raises(ApiError) as gone:
        Client.from_config(first).me()  # one token per member: the old machine's stops working
    assert gone.value.status == 401


def test_collaborators_join_and_strangers_are_told_why_not(team, tmp_path, capsys):
    alice, _, _ = team
    assert alice.cli("settings", "--github-repo", "acme/shop", "--github-allow", "collaborators") == 0
    FakeGitHub.approve_as = "tok-mike"
    mike = newcomer(alice, tmp_path, "mike")
    assert mike.cli("login", "--no-browser", "--name", "mike") == 0
    assert Client.from_config(load_config(str(mike.repo))).me()["member"]["name"] == "mike"
    FakeGitHub.approve_as = "tok-eve"
    eve = newcomer(alice, tmp_path, "eve")
    capsys.readouterr()
    assert eve.cli("login", "--no-browser") != 0
    assert "eve-gh is not on this project's list or a collaborator on acme/shop" in capsys.readouterr().err


def test_join_codes_only_until_an_admin_allows_github(team, tmp_path, capsys):
    alice, _, _ = team
    sara = newcomer(alice, tmp_path, "sara")
    capsys.readouterr()
    assert sara.cli("login", "--no-browser") != 0
    assert "--github-allow" in capsys.readouterr().err


def test_the_allow_list_is_validated(team, capsys):
    alice, _, _ = team
    assert alice.cli("settings", "--github-allow", "not a login!") != 0
    assert alice.cli("settings", "--github-allow", " Sara-GH, collaborators,sara-gh ") == 0
    assert alice.client().status()["project"]["settings"]["github_allow"] == "Sara-GH,collaborators,sara-gh"


# --------------------------------------------------------------------------- service, without HTTP


class Users:
    client_id, web_url = "Iv1.test", "https://github.com"

    def __init__(self, fail: int | None = None) -> None:
        self.fail = fail

    def user(self, token: str) -> GitHubUser:
        if self.fail or token not in USERS:
            raise GitHubError(self.fail or 401, "nope")
        return GitHubUser(*USERS[token])

    def can_push(self, token: str, repo: str) -> bool:
        return token in PUSHERS


def test_service_rules(db, clock):
    svc = Ensemble(db, clock=clock, github_users=Users())  # type: ignore[arg-type]
    created = svc.projects.create("shop", admin_name="alice")
    pid = created["project"]["id"]
    alice = svc.projects.authenticate(pid, created["admin_token"])
    with pytest.raises(PermissionDenied, match="join codes only"):
        svc.projects.github_join(pid, "tok-sara")
    svc.projects.update_settings(alice, {"github_allow": "sara-gh,collaborators"})
    with pytest.raises(Unauthorized):
        svc.projects.github_join(pid, "tok-unknown")
    with pytest.raises(PermissionDenied, match="not on this project's list"):  # no repo linked: list only
        svc.projects.github_join(pid, "tok-mike")
    svc.projects.update_settings(alice, {"github_repo": "acme/shop"})
    assert svc.projects.github_join(pid, "tok-mike")["member"]["name"] == "mike-gh"
    sara = svc.projects.github_join(pid, "tok-sara", "sara")
    assert sara["member"]["name"] == "sara"
    again = svc.projects.github_join(pid, "tok-sara", "other-name")
    assert again["member"]["id"] == sara["member"]["id"]
    assert again["token"] != sara["token"]
    svc.projects.revoke(alice, "sara")
    with pytest.raises(PermissionDenied, match="revoked"):
        svc.projects.github_join(pid, "tok-sara")
    events = [e for e in svc.store.events.latest(pid, 50) if e["type"] == "member.joined"]
    assert {e["payload"].get("login") for e in events} >= {"mike-gh", "sara-gh"}


def test_without_a_client_id_there_is_no_github_login(db, clock):
    svc = Ensemble(db, clock=clock)
    pid = svc.projects.create("shop")["project"]["id"]
    with pytest.raises(NotFound, match="ENSEMBLE_GITHUB_CLIENT_ID"):
        svc.projects.github_join(pid, "tok-sara")
