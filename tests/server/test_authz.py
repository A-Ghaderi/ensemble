"""Who may call what: every route of the app, attacked from outside the project and from inside it.

The route list is read from the app, so a new route is covered (and must be classified) the day it is
added: a route missing from :data:`OPEN` and not under a guarded prefix fails the test."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from ensemble.server.app import create_app

ADMIN = "server-admin-token"
OPEN = {
    ("GET", "/api/v1/health"),
    ("POST", "/api/v1/join"),  # a join code is the credential
    ("GET", "/api/v1/auth/github"),
    ("POST", "/api/v1/login/github"),  # a GitHub token is the credential
    ("POST", "/api/v1/github/webhook"),  # signed with the webhook secret (tests/server/test_github.py)
    ("GET", "/api/v1/p/{pid}/stream"),  # token or single-use ticket, checked below
    ("GET", "/api/v1/p/{pid}/inbox/stream"),
}
DUMMY = {"pid": None, "sid": "ses_x", "iid": "int_x", "did": "dec_x", "name": "sara", "channel": "slack",
         "key": "k", "mute_id": "1"}  # fmt: skip


@pytest.fixture
def api(svc, team):
    app = create_app(service=svc, admin_token=ADMIN)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield app, client


def _routes(app):
    """Every documented route (the OpenAPI document flattens included routers)."""
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api/"):
            for method in sorted(methods):
                yield method.upper(), path


def _url(path: str, pid: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: pid if m.group(1) == "pid" else DUMMY[m.group(1)], path)


def _call(client, method: str, url: str, token: str | None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = None if method in ("GET", "DELETE") else {}
    return client.request(method, url, headers=headers, json=body)


def test_every_route_is_classified(api):
    app, _ = api
    for method, path in _routes(app):
        guarded = path.startswith(("/api/v1/p/{pid}/", "/api/v1/admin/"))
        assert guarded or (method, path) in OPEN, f"unclassified route {method} {path}"


def test_project_routes_refuse_no_token_and_other_projects_tokens(api, svc, team):
    app, client = api
    stranger = svc.projects.create("elsewhere", "guarded", admin_name="eve")["admin_token"]
    checked = 0
    for method, path in _routes(app):
        if not path.startswith("/api/v1/p/{pid}/") or (method, path) in OPEN:
            continue
        url = _url(path, team.pid)
        for token in (None, stranger, "not-a-token", ADMIN):
            got = _call(client, method, url, token)
            assert got.status_code == 401, f"{method} {path} with {token!r}: {got.status_code}"
        checked += 1
    assert checked > 40


def test_server_admin_routes_refuse_members_and_project_admins(api, team):
    app, client = api
    for method, path in _routes(app):
        if path.startswith("/api/v1/admin/"):
            url = _url(path, team.pid)
            for token in (None, team.tokens["sara"], team.tokens["aref"]):
                assert _call(client, method, url, token).status_code == 401, f"{method} {path}"


def test_streams_need_a_token_or_a_fresh_single_use_ticket(api, svc, team):
    _, client = api
    stranger = svc.projects.create("elsewhere", "guarded", admin_name="eve")["admin_token"]
    for path in ("stream", "inbox/stream"):
        url = f"/api/v1/p/{team.pid}/{path}"
        assert client.get(url).status_code == 401
        assert client.get(url, params={"token": stranger}).status_code == 401
        assert client.get(url, params={"ticket": "made-up"}).status_code == 401
    headers = {"Authorization": f"Bearer {team.tokens['sara']}"}
    ticket = client.post(f"/api/v1/p/{team.pid}/stream-ticket", headers=headers).json()["ticket"]
    other = svc.projects.create("other", "guarded", admin_name="olga")["project"]["id"]
    assert client.get(f"/api/v1/p/{other}/stream", params={"ticket": ticket}).status_code == 401  # not here


def test_members_cannot_act_on_a_teammates_things(api, svc, team):
    _, client = api
    pid = team.pid
    sara = {"Authorization": f"Bearer {team.tokens['sara']}"}
    mike = {"Authorization": f"Bearer {team.tokens['mike']}"}
    base = f"/api/v1/p/{pid}"
    sid = team.s("sara")
    intent = client.post(f"{base}/intents", headers=sara, json={"title": "Cart", "session_id": sid}).json()["intent"]
    claim = client.post(f"{base}/claims", headers=sara, json={"patterns": ["src/a.py"], "session_id": sid}).json()
    claim_id = claim["claims"][0]["id"]
    mute = client.post(f"{base}/mutes", headers=sara, json={"path": "src/x.py", "minutes": 10}).json()
    svc.notifications.send_message(team.m("aref"), "sara", "hello")
    [note] = [n for n in svc.notifications.pending(team.m("sara"), None) if n["kind"] == "message"]

    attempts = [
        ("PATCH", f"/intents/{intent['id']}", {"status": "abandoned"}),
        ("POST", f"/sessions/{sid}/end", {}),
        ("POST", f"/sessions/{sid}/heartbeat", {"status": "idle"}),
        ("POST", "/claims/release", {"claim_ids": [claim_id]}),
        ("POST", "/edits", {"session_id": sid, "path": "src/a.py"}),
        ("POST", "/intents", {"title": "in her name", "session_id": sid}),
        ("POST", "/claims", {"patterns": ["src/b.py"], "session_id": sid}),
        ("POST", "/check", {"path": "src/a.py", "session_id": sid}),
        ("DELETE", f"/mutes/{mute['id']}", None),
        ("PATCH", "/settings", {"policy": "advisory"}),
        ("POST", "/join-code", {}),
        ("POST", "/members/sara/revoke", {}),
        ("POST", "/forget", {"name": "sara"}),
        ("GET", "/export?all=true", None),
        ("PUT", "/alerts/slack", {"url": "https://hooks.slack.com/services/T/B/x"}),
    ]
    for method, path, body in attempts:
        got = client.request(method, base + path, headers=mike, json=body)
        assert got.status_code in (403, 404, 422), f"mike {method} {path}: {got.status_code} {got.text[:200]}"

    # acknowledging or marking delivered someone else's notification changes nothing
    client.post(f"{base}/notifications/ack", headers=mike, json={"ids": [note["id"]]})
    client.post(f"{base}/notifications/delivered", headers=mike, json={"ids": [note["id"]]})
    assert [n["id"] for n in svc.notifications.pending(team.m("sara"), None) if n["kind"] == "message"] == [note["id"]]
    # and sara's things are untouched
    assert svc.intents.get(pid, intent["id"])["status"] == "active"
    assert svc.sessions.get(pid, sid)["status"] != "ended"
    assert any(c["id"] == claim_id for c in svc.views.ctx.active_claims(pid))


def test_the_dashboard_is_served_with_a_strict_content_security_policy(api):
    _, client = api
    page = client.get("/")
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy
    assert "'unsafe-inline'" not in policy
    assert "frame-ancestors 'none'" in policy
    assert page.headers["x-frame-options"] == "DENY"
    assert "<script>" not in page.text  # no inline script for the policy to refuse
    assert "style=" not in page.text
    for url in ("/static/js/main.js", "/api/v1/health"):
        got = client.get(url)
        assert got.headers["x-content-type-options"] == "nosniff"
        assert got.headers["referrer-policy"] == "no-referrer"
    assert "content-security-policy" not in client.get("/api/v1/health").headers


def test_bodies_over_the_cap_are_refused_before_anything_reads_them(svc, team, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_MAX_BODY_BYTES", "4096")
    with TestClient(create_app(service=svc, admin_token=ADMIN)) as client:
        url = f"/api/v1/p/{team.pid}/messages"
        big = {"to": "sara", "body": "x" * 10_000}
        assert client.post(url, json=big).status_code == 413  # no token needed to be refused
        chunks = (b'{"to": "sara", "body": "' + b"x" * 1000 for _ in range(8))  # no Content-Length
        assert client.post(url, content=chunks, headers={"Content-Type": "application/json"}).status_code == 413
        headers = {"Authorization": f"Bearer {team.tokens['aref']}"}
        assert client.post(url, json={"to": "sara", "body": "hi"}, headers=headers).status_code == 200


def test_guessing_join_codes_is_stopped_per_project(api, team):
    _, client = api
    wrong = {"project_id": team.pid, "join_code": "0000-0000-0000", "name": "mallory"}
    codes = [client.post("/api/v1/join", json=wrong).status_code for _ in range(25)]
    assert codes[:20] == [403] * 20
    assert set(codes[20:]) == {429}
    right = {"project_id": team.pid, "join_code": team.join_code, "name": "newbie"}
    assert client.post("/api/v1/join", json=right).status_code == 429  # wait it out, even with the code
