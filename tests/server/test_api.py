from __future__ import annotations

import http.client
import json
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from ensemble.server import semantic
from ensemble.server.app import create_app
from ensemble.server.semantic import ClaudeJudge, default_judge, lexical_judge

ADM = "adm"


@pytest.fixture
def client(tmp_path):
    app = create_app(db_path=str(tmp_path / "api.db"), admin_token=ADM)
    with TestClient(app) as c:
        yield c


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def proj(client):
    r = client.post("/api/v1/admin/projects", json={"name": "acme-shop", "admin_name": "aref"}, headers=H(ADM))
    assert r.status_code == 200, r.text
    out = r.json()
    pid = out["project"]["id"]
    toks = {"aref": out["admin_token"]}
    for name in ("sara", "mike"):
        j = client.post("/api/v1/join", json={"project_id": pid, "join_code": out["join_code"], "name": name})
        assert j.status_code == 200, j.text
        toks[name] = j.json()["token"]
    sess = {}
    for name, tok in toks.items():
        s = client.post(
            f"/api/v1/p/{pid}/sessions",
            json={"external_id": f"x-{name}", "cwd": f"/w/{name}", "branch": "main"},
            headers=H(tok),
        )
        assert s.status_code == 200, s.text
        sess[name] = s.json()["id"]
    return {"pid": pid, "tok": toks, "sid": sess, "join_code": out["join_code"], "base": f"/api/v1/p/{pid}"}


# ------------------------------------------------------------------ public / admin


def test_health(client):
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["version"]


def test_admin_auth(client):
    body = {"name": "x"}
    assert client.post("/api/v1/admin/projects", json=body).status_code == 401
    assert client.post("/api/v1/admin/projects", json=body, headers=H("wrong")).status_code == 401
    assert client.post("/api/v1/admin/projects", json=body, headers={"Authorization": "adm"}).status_code == 401
    r = client.post("/api/v1/admin/projects", json=body, headers=H(ADM))
    assert r.status_code == 200
    assert "admin_token" not in r.json()
    assert r.json()["detail"] if r.status_code != 200 else True


def test_admin_validation(client):
    assert client.post("/api/v1/admin/projects", json={"name": ""}, headers=H(ADM)).status_code == 422
    assert (
        client.post("/api/v1/admin/projects", json={"name": "x", "policy": "yolo"}, headers=H(ADM)).status_code == 422
    )
    assert client.post("/api/v1/admin/projects", json={}, headers=H(ADM)).status_code == 422


def test_rotate_join_code(client, proj):
    url = f"/api/v1/admin/projects/{proj['pid']}/join-code"
    assert client.post(url, headers=H(proj["tok"]["aref"])).status_code == 401  # member token is not admin
    r = client.post(url, headers=H(ADM))
    assert r.status_code == 200
    new = r.json()["join_code"]
    assert (
        client.post(
            "/api/v1/join", json={"project_id": proj["pid"], "join_code": proj["join_code"], "name": "zed"}
        ).status_code
        == 403
    )
    assert (
        client.post("/api/v1/join", json={"project_id": proj["pid"], "join_code": new, "name": "zed"}).status_code
        == 200
    )
    assert client.post("/api/v1/admin/projects/prj_nope/join-code", headers=H(ADM)).status_code == 404


def test_join_errors(client, proj):
    j = lambda **kw: client.post("/api/v1/join", json={"project_id": proj["pid"], "join_code": proj["join_code"], **kw})  # noqa: E731
    assert j(name="sara").status_code == 409
    assert j(name="all").status_code == 422
    assert (
        client.post("/api/v1/join", json={"project_id": proj["pid"], "join_code": "nope", "name": "q"}).status_code
        == 403
    )
    assert client.post("/api/v1/join", json={"project_id": proj["pid"]}).status_code == 422
    r = j(name="sara")
    assert set(r.json()) == {"detail"}


# ------------------------------------------------------------------ auth on every project route

ROUTES = [
    ("GET", "/me", None),
    ("GET", "/status", None),
    ("PATCH", "/settings", {"policy": "strict"}),
    ("POST", "/sessions", {}),
    ("POST", "/sessions/resolve", {"cwd": "/w"}),
    ("POST", "/sessions/ses_x/heartbeat", {}),
    ("POST", "/sessions/ses_x/end", None),
    ("POST", "/intents", {"title": "t"}),
    ("PATCH", "/intents/int_x", {"title": "t"}),
    ("GET", "/intents", None),
    ("POST", "/claims", {"patterns": ["a"]}),
    ("POST", "/claims/release", {}),
    ("GET", "/claims", None),
    ("POST", "/check", {"path": "a.py"}),
    ("POST", "/check/batch", {"paths": ["a.py"]}),
    ("POST", "/edits", {"session_id": "s", "path": "a.py"}),
    ("GET", "/files?path=a.py", None),
    ("POST", "/handoff", {"path": "a.py"}),
    ("POST", "/messages", {"to": "all", "body": "x"}),
    ("GET", "/notifications", None),
    ("POST", "/notifications/ack", {"ids": []}),
    ("POST", "/decisions", {"title": "t"}),
    ("GET", "/decisions", None),
    ("PATCH", "/decisions/dec_x", {"status": "superseded"}),
    ("GET", "/briefing", None),
    ("GET", "/events", None),
    ("GET", "/stream", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_project_route_requires_member_token(client, proj, method, path, body):
    other = client.post("/api/v1/admin/projects", json={"name": "other", "admin_name": "eve"}, headers=H(ADM)).json()
    url = proj["base"] + path
    for headers in ({}, H("ens_wrong"), H(ADM), H(other["admin_token"]), {"Authorization": proj["tok"]["sara"]}):
        r = client.request(method, url, json=body, headers=headers)
        assert r.status_code == 401, (headers, r.status_code, r.text)
        assert "detail" in r.json()


def test_unknown_project_is_401(client, proj):
    assert client.get("/api/v1/p/prj_nope/me", headers=H(proj["tok"]["sara"])).status_code == 401


# ------------------------------------------------------------------ validation


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/intents", {}),
        ("POST", "/intents", {"title": ""}),
        ("POST", "/intents", {"title": "t", "claim_mode": "mine"}),
        ("PATCH", "/intents/int_x", {"status": "finished"}),
        ("POST", "/claims", {"patterns": []}),
        ("POST", "/claims", {"patterns": ["a"], "mode": "locked"}),
        ("POST", "/claims", {"patterns": ["a"], "ttl_minutes": 0}),
        ("POST", "/check", {}),
        ("POST", "/check", {"path": ""}),
        ("POST", "/check", {"path": "a", "symbols": "notalist"}),
        ("POST", "/edits", {"path": "a.py"}),
        ("POST", "/messages", {"to": "sara", "body": ""}),
        ("POST", "/notifications/ack", {"ids": ["x"]}),
        ("POST", "/decisions", {"title": ""}),
        ("PATCH", "/decisions/dec_x", {"status": "gone"}),
        ("PATCH", "/settings", {"policy": "chaos"}),
        ("POST", "/sessions/ses_x/heartbeat", {"status": "ended"}),
        ("GET", "/notifications?limit=0", None),
        ("GET", "/events?limit=1000", None),
        ("GET", "/files", None),
    ],
)
def test_validation_errors(client, proj, method, path, body):
    r = client.request(method, proj["base"] + path, json=body, headers=H(proj["tok"]["aref"]))
    assert r.status_code == 422, r.text


# ------------------------------------------------------------------ happy paths


def test_me_status_settings(client, proj):
    b, ta, ts = proj["base"], proj["tok"]["aref"], proj["tok"]["sara"]
    me = client.get(b + "/me", headers=H(ts)).json()
    assert me["member"]["name"] == "sara"
    assert me["project"]["id"] == proj["pid"]
    assert "token_hash" not in me["member"]
    st = client.get(b + "/status", headers=H(ts)).json()
    assert len(st["sessions"]) == 3
    assert {m["name"] for m in st["members"]} == {"aref", "sara", "mike"}
    assert all("token_hash" not in m for m in st["members"])
    assert client.patch(b + "/settings", json={"policy": "strict"}, headers=H(ts)).status_code == 403
    r = client.patch(b + "/settings", json={"policy": "strict", "recent_edit_minutes": 10}, headers=H(ta))
    assert r.status_code == 200
    assert r.json()["settings"]["policy"] == "strict"
    assert client.patch(b + "/settings", json={"recent_edit_minutes": -1}, headers=H(ta)).status_code == 422


def test_sessions_routes(client, proj):
    b, t, sid = proj["base"], proj["tok"]["sara"], proj["sid"]["sara"]
    again = client.post(b + "/sessions", json={"external_id": "x-sara"}, headers=H(t)).json()
    assert again["id"] == sid
    assert client.post(b + "/sessions/resolve", json={"cwd": "/w/sara"}, headers=H(t)).json()["id"] == sid
    assert client.post(b + "/sessions/resolve", json={"cwd": "/nowhere"}, headers=H(t)).status_code == 404
    hb = client.post(b + f"/sessions/{sid}/heartbeat", json={"focus": "vat", "status": "idle"}, headers=H(t)).json()
    assert hb["focus"] == "vat"
    assert hb["status"] == "idle"
    assert client.post(b + f"/sessions/{sid}/heartbeat", json={}, headers=H(proj["tok"]["mike"])).status_code == 403
    assert client.post(b + "/sessions/ses_nope/heartbeat", json={}, headers=H(t)).status_code == 404
    end = client.post(b + f"/sessions/{sid}/end", headers=H(t)).json()
    assert end["status"] == "ended"


def test_intents_claims_check_flow(client, proj):
    b, tok, sid = proj["base"], proj["tok"], proj["sid"]
    r = client.post(
        b + "/intents",
        json={
            "session_id": sid["aref"],
            "title": "Decimal money",
            "scope": ["billing/money.py"],
            "symbols": ["Money"],
            "claim_mode": "exclusive",
        },
        headers=H(tok["aref"]),
    )
    assert r.status_code == 200, r.text
    iid = r.json()["intent"]["id"]
    assert [c["mode"] for c in r.json()["claims"]] == ["exclusive"]
    assert [i["id"] for i in client.get(b + "/intents?status=active", headers=H(tok["sara"])).json()] == [iid]
    assert len(client.get(b + "/intents", headers=H(tok["sara"])).json()) == 1
    # mike is blocked
    chk = client.post(
        b + "/check",
        json={"session_id": sid["mike"], "path": "billing/money.py", "symbols": ["Money.add"]},
        headers=H(tok["mike"]),
    ).json()
    assert chk["decision"] == "deny"
    assert chk["conflicts"][0]["kind"] == "claim"
    assert "[Ensemble]" in chk["context"]
    batch = client.post(
        b + "/check/batch",
        json={"session_id": sid["mike"], "paths": ["billing/money.py", "web/a.ts"]},
        headers=H(tok["mike"]),
    ).json()
    assert {k: v["decision"] for k, v in batch["results"].items()} == {"billing/money.py": "deny", "web/a.ts": "allow"}
    # exclusive over exclusive: 409 with detail
    r = client.post(
        b + "/claims",
        json={"session_id": sid["mike"], "patterns": ["billing/**"], "mode": "exclusive"},
        headers=H(tok["mike"]),
    )
    assert r.status_code == 409
    assert "aref" in r.json()["detail"]
    r = client.post(
        b + "/claims",
        json={"session_id": sid["mike"], "patterns": ["web/**"], "mode": "soft", "ttl_minutes": 30},
        headers=H(tok["mike"]),
    )
    assert r.status_code == 200
    assert r.json()["conflicts"] == []
    assert len(client.get(b + "/claims", headers=H(tok["sara"])).json()) == 2
    # handoff
    h = client.post(
        b + "/handoff",
        json={"path": "billing/money.py", "message": "pls", "session_id": sid["mike"]},
        headers=H(tok["mike"]),
    )
    assert h.json() == {"notified": ["aref"]}
    assert client.post(b + "/handoff", json={"path": "nothing.py"}, headers=H(tok["mike"])).status_code == 404
    # someone else's intent: 403; owner completes → claims released
    assert client.patch(b + f"/intents/{iid}", json={"status": "done"}, headers=H(tok["sara"])).status_code == 403
    up = client.patch(
        b + f"/intents/{iid}", json={"status": "done", "handoff_note": "all Decimal now"}, headers=H(tok["aref"])
    )
    assert up.status_code == 200
    assert up.json()["intent"]["status"] == "done"
    assert client.patch(b + "/intents/int_nope", json={"title": "x"}, headers=H(tok["aref"])).status_code == 404
    assert (
        client.post(
            b + "/check", json={"session_id": sid["mike"], "path": "billing/money.py"}, headers=H(tok["mike"])
        ).json()["decision"]
        == "allow"
    )
    rel = client.post(b + "/claims/release", json={"patterns": ["web/**"]}, headers=H(tok["mike"]))
    assert rel.json() == {"released": 1}
    assert client.get(b + "/claims", headers=H(tok["mike"])).json() == []


def test_edits_files_notifications(client, proj):
    b, tok, sid = proj["base"], proj["tok"], proj["sid"]
    r = client.post(
        b + "/edits",
        json={
            "session_id": sid["mike"],
            "path": "web/checkout.ts",
            "symbols": ["pay"],
            "tool": "Edit",
            "lines_added": 3,
            "imports": ["billing/api.py"],
        },
        headers=H(tok["mike"]),
    )
    assert r.status_code == 200
    assert r.json()["edit"]["path"] == "web/checkout.ts"
    assert (
        client.post(b + "/edits", json={"session_id": sid["mike"], "path": "x"}, headers=H(tok["sara"])).status_code
        == 403
    )
    r = client.post(
        b + "/edits",
        json={"session_id": sid["aref"], "path": "billing/api.py", "symbols": ["charge"]},
        headers=H(tok["aref"]),
    )
    assert r.json()["notifications_created"] == 1
    f = client.get(b + "/files", params={"path": "billing/api.py"}, headers=H(tok["sara"])).json()
    assert f["dependents"] == ["web/checkout.ts"]
    assert f["recent_edits"][0]["symbols"] == ["charge"]
    f = client.get(b + "/files", params={"path": "web/checkout.ts"}, headers=H(tok["sara"])).json()
    assert f["imports"] == ["billing/api.py"]
    assert f["claims"][0]["source"] == "auto"
    n = client.get(b + "/notifications", params={"session_id": sid["mike"]}, headers=H(tok["mike"])).json()
    assert [x["kind"] for x in n] == ["edit_impact"]
    n = client.get(
        b + "/notifications", params={"session_id": sid["mike"], "mark_delivered": "true"}, headers=H(tok["mike"])
    ).json()
    assert len(n) == 1
    assert client.get(b + "/notifications", params={"session_id": sid["mike"]}, headers=H(tok["mike"])).json() == []
    again = client.get(b + "/notifications", params={"include_delivered": "true"}, headers=H(tok["mike"])).json()
    assert len(again) == 1
    ack = client.post(b + "/notifications/ack", json={"ids": [again[0]["id"]]}, headers=H(tok["mike"]))
    assert ack.json() == {"acked": 1}
    assert client.get(b + "/notifications", params={"include_delivered": "true"}, headers=H(tok["mike"])).json() == []
    assert (
        client.get(b + "/notifications", params={"session_id": sid["aref"]}, headers=H(tok["mike"])).status_code == 403
    )


def test_messages_decisions_briefing_events(client, proj):
    b, tok, sid = proj["base"], proj["tok"], proj["sid"]
    assert client.post(b + "/messages", json={"to": "sara", "body": "hi"}, headers=H(tok["aref"])).json() == {
        "notifications": 1
    }
    assert client.post(b + "/messages", json={"to": "all", "body": "yo"}, headers=H(tok["aref"])).json() == {
        "notifications": 2
    }
    assert client.post(b + "/messages", json={"to": "ghost", "body": "x"}, headers=H(tok["aref"])).status_code == 404
    d = client.post(
        b + "/decisions",
        json={"title": "All money is Decimal", "body": "no float", "tags": ["billing"]},
        headers=H(tok["aref"]),
    )
    assert d.status_code == 200
    did = d.json()["id"]
    assert [x["id"] for x in client.get(b + "/decisions", params={"q": "Decimal"}, headers=H(tok["sara"])).json()] == [
        did
    ]
    assert (
        client.patch(b + f"/decisions/{did}", json={"status": "superseded"}, headers=H(tok["sara"])).json()["status"]
        == "superseded"
    )
    assert client.get(b + "/decisions", headers=H(tok["sara"])).json() == []
    assert len(client.get(b + "/decisions", params={"include_superseded": "true"}, headers=H(tok["sara"])).json()) == 1
    assert client.patch(b + "/decisions/dec_nope", json={"status": "active"}, headers=H(tok["sara"])).status_code == 404
    br = client.get(b + "/briefing", params={"session_id": sid["sara"]}, headers=H(tok["sara"])).json()
    assert br["text"].startswith("# Ensemble team briefing")
    assert "Message from aref" in br["text"]
    assert len(br["text"]) <= 6000
    ev = client.get(b + "/events", params={"limit": 5}, headers=H(tok["sara"])).json()
    ids = [e["id"] for e in ev]
    assert len(ev) == 5
    assert ids == sorted(ids)
    assert ev[-1]["type"] == "decision.updated"
    after = client.get(b + "/events", params={"after": ids[0]}, headers=H(tok["sara"])).json()
    assert [e["id"] for e in after] == ids[1:]


def test_dashboard_index(client):
    r = client.get("/")
    assert r.status_code == 200
    ctype = r.headers["content-type"]
    assert "text/html" in ctype or r.json()["ok"] is True


def test_openapi_lists_routes(client):
    paths = client.get("/api/openapi.json").json()["paths"]
    for p in ("/api/v1/health", "/api/v1/join", "/api/v1/p/{pid}/check", "/api/v1/p/{pid}/stream"):
        assert p in paths


# ------------------------------------------------------------------ SSE over a real server


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live_server(tmp_path):
    import uvicorn

    app = create_app(db_path=str(tmp_path / "live.db"), admin_token=ADM)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started
    yield app, port
    server.should_exit = True
    th.join(5)


def _read_sse(
    port: int, path: str, want_events: int, timeout: float = 8.0, headers: dict | None = None
) -> tuple[int, list[dict]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("GET", path, headers=headers or {})
    resp = conn.getresponse()
    if resp.status != 200:
        return resp.status, []
    assert resp.getheader("content-type").startswith("text/event-stream")
    events, cur = [], {}
    deadline = time.time() + timeout
    while len(events) < want_events and time.time() < deadline:
        line = resp.readline().decode().rstrip("\r\n")
        if line == "":
            if "data" in cur:
                events.append(cur)
            cur = {}
            continue
        if line.startswith(":"):
            continue
        k, _, v = line.partition(": ")
        cur[k] = v
    conn.close()
    return 200, events


def test_sse_stream(live_server):
    app, port = live_server
    svc = app.state.ensemble
    out = svc.projects.create("acme", admin_name="aref")
    pid, tok = out["project"]["id"], out["admin_token"]
    member = svc.projects.authenticate(pid, tok)
    # unauthenticated → 401, never streams
    status, _ = _read_sse(port, f"/api/v1/p/{pid}/stream", 1)
    assert status == 401
    status, _ = _read_sse(port, f"/api/v1/p/{pid}/stream?token=bad", 1)
    assert status == 401
    # history replay with ?after= and token in the query string (EventSource style)
    status, evs = _read_sse(port, f"/api/v1/p/{pid}/stream?token={tok}&after=0", 0)
    assert status == 200
    svc.decisions.record(member, "All money is Decimal")
    first = svc.views.events(pid, 0, 1)[0]["id"]  # latest event id
    status, evs = _read_sse(port, f"/api/v1/p/{pid}/stream?token={tok}&after={first - 1}", 1)
    assert status == 200
    assert evs[0]["event"] == "decision.recorded"
    assert int(evs[0]["id"]) == first
    assert json.loads(evs[0]["data"])["payload"]["decision"]["title"] == "All money is Decimal"

    # live: an event produced after connecting is pushed (bearer header auth)
    def later():
        time.sleep(0.5)
        svc.notifications.send_message(member, "all", "hello stream")

    threading.Thread(target=later, daemon=True).start()
    status, evs = _read_sse(port, f"/api/v1/p/{pid}/stream", 1, headers=H(tok))
    assert status == 200
    assert evs
    assert evs[0]["event"] == "message"
    assert json.loads(evs[0]["data"])["payload"]["body"] == "hello stream"


# ------------------------------------------------------------------ semantic judge


def test_lexical_judge():
    me = {"id": "a", "title": "Change auth token format", "description": "parseToken signing", "symbols": []}
    near = {"id": "b", "title": "Token parser refresh", "description": "token_parser for auth", "symbols": []}
    far = {"id": "c", "title": "Dark mode for settings page", "description": "", "symbols": []}
    out = lexical_judge(me, [near, far, {"id": "d", "title": "", "description": ""}])
    assert [o["intent_id"] for o in out] == ["b"]
    assert out[0]["source"] == "lexical"
    assert out[0]["severity"] in ("low", "medium")
    assert "token" in out[0]["reason"]
    assert lexical_judge({"id": "x", "title": "the a of"}, [near]) == []


def test_default_judge_modes(monkeypatch):
    monkeypatch.setenv("ENSEMBLE_SEMANTIC", "off")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert default_judge() is lexical_judge
    monkeypatch.setenv("ENSEMBLE_SEMANTIC", "auto")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(semantic.os.path, "isdir", lambda p: False)
    assert default_judge() is lexical_judge


class _FakeMessages:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        return self.behaviour(kw)


class _FakeAnthropic:
    behaviour = None

    def __init__(self, **kw):
        self.beta = type("B", (), {})()
        self.beta.messages = _FakeMessages(_FakeAnthropic.behaviour)
        self.messages = self.beta.messages


def _resp(text, stop="end_turn"):
    block = type("Blk", (), {"type": "text", "text": text})()
    return type("Resp", (), {"content": [block], "stop_reason": stop})()


@pytest.fixture
def fake_anthropic(monkeypatch):
    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", _FakeAnthropic)
    return _FakeAnthropic


INTENT = {"id": "new", "title": "Change auth token format", "description": "token parser", "scope": ["api/**"]}
OTHERS = [{"id": "o1", "title": "Mobile token parser refresh", "description": "", "member_name": "sara"}]


def test_claude_judge_parses_and_filters(fake_anthropic):
    fake_anthropic.behaviour = lambda kw: _resp(
        json.dumps(
            {
                "overlaps": [
                    {"intent_id": "o1", "severity": "high", "reason": "same token format"},
                    {"intent_id": "ghost", "severity": "low", "reason": "hallucinated"},
                ]
            }
        )
    )
    j = ClaudeJudge(model="test-model")
    out = j(INTENT, OTHERS)
    assert out == [{"intent_id": "o1", "severity": "high", "reason": "same token format", "source": "claude"}]
    call = j.client.beta.messages.calls[0]
    assert call["model"] == "test-model"
    assert json.loads(call["messages"][0]["content"])["existing_work"][0]["id"] == "o1"
    assert j(INTENT, []) == []
    assert len(j.client.beta.messages.calls) == 1  # no call without candidates


def test_claude_judge_falls_back_to_lexical(fake_anthropic):
    import anthropic

    fake_anthropic.behaviour = lambda kw: _resp("not json")
    assert ClaudeJudge()(INTENT, OTHERS) == lexical_judge(INTENT, OTHERS)
    fake_anthropic.behaviour = lambda kw: _resp("{}", stop="refusal")
    assert ClaudeJudge()(INTENT, OTHERS) == lexical_judge(INTENT, OTHERS)

    def conn_err(kw):
        raise anthropic.APIConnectionError(request=None)  # type: ignore[arg-type]

    fake_anthropic.behaviour = conn_err
    assert ClaudeJudge()(INTENT, OTHERS) == lexical_judge(INTENT, OTHERS)


def test_claude_judge_never_raises_on_unexpected_shape(fake_anthropic):
    fake_anthropic.behaviour = lambda kw: _resp("[]")  # valid JSON, wrong shape
    assert ClaudeJudge()(INTENT, OTHERS) in ([], lexical_judge(INTENT, OTHERS))


def _first_frame_after(port, path, headers, trigger, timeout=5.0):
    """Open an SSE stream, run *trigger* once it is connected, and time the first data frame."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("GET", path, headers=headers)
    resp = conn.getresponse()
    assert resp.status == 200
    assert resp.readline().startswith(b"retry:")  # the stream is live
    resp.readline()
    time.sleep(0.2)  # let the server reach its wait
    started = time.monotonic()
    threading.Thread(target=trigger, daemon=True).start()
    frame: dict[str, str] = {}
    while "data" not in frame:
        line = resp.readline().decode().rstrip("\r\n")
        if line and not line.startswith(":"):
            key, _, value = line.partition(": ")
            frame[key] = value
        if frame.get("event") == "ready" and "data" in frame:
            frame = {}  # the inbox's end-of-backlog marker, not a change
    elapsed = time.monotonic() - started
    conn.close()
    return frame, elapsed


def test_streams_push_on_commit_not_on_a_timer(live_server):
    app, port = live_server
    svc = app.state.ensemble
    out = svc.projects.create("acme", admin_name="aref")
    pid = out["project"]["id"]
    aref = svc.projects.authenticate(pid, out["admin_token"])
    sara_tok = svc.projects.join(pid, out["join_code"], "sara")["token"]

    frame, elapsed = _first_frame_after(
        port, f"/api/v1/p/{pid}/stream", H(out["admin_token"]), lambda: svc.decisions.record(aref, "Use Decimal")
    )
    assert frame["event"] == "decision.recorded"
    assert elapsed < 0.5, f"event took {elapsed:.3f}s"  # the fallback poll is 5 s: this was a push

    frame, elapsed = _first_frame_after(
        port,
        f"/api/v1/p/{pid}/inbox/stream",
        H(sara_tok),
        lambda: svc.notifications.send_message(aref, "sara", "ping"),
    )
    assert frame["event"] == "notification"
    assert json.loads(frame["data"])["body"] == "«ping»"
    assert elapsed < 0.5, f"notification took {elapsed:.3f}s"


def test_inbox_stream_is_private_and_reports_reads(live_server):
    app, port = live_server
    svc = app.state.ensemble
    out = svc.projects.create("acme", admin_name="aref")
    pid = out["project"]["id"]
    aref = svc.projects.authenticate(pid, out["admin_token"])
    sara = svc.projects.join(pid, out["join_code"], "sara")
    mike = svc.projects.join(pid, out["join_code"], "mike")
    svc.notifications.send_message(aref, "sara", "for sara only")
    svc.notifications.send_message(aref, "mike", "for mike")

    # history from after=0: sara sees only her own notification
    status, frames = _read_sse(port, f"/api/v1/p/{pid}/inbox/stream?after=0", 1, headers=H(sara["token"]))
    assert status == 200
    assert [json.loads(f["data"])["body"] for f in frames] == ["«for sara only»"]
    status, frames = _read_sse(port, f"/api/v1/p/{pid}/inbox/stream?after=0", 2, headers=H(sara["token"]))
    assert [f["event"] for f in frames] == ["notification", "ready"]
    note_id = int(frames[0]["id"])

    # another device marks it delivered: the open stream reports the read
    def deliver():
        client = TestClient(app)
        r = client.post(f"/api/v1/p/{pid}/notifications/delivered", json={"ids": [note_id]}, headers=H(mike["token"]))
        assert r.json() == {"delivered": 0}  # mike can't touch sara's notifications
        r = client.post(f"/api/v1/p/{pid}/notifications/delivered", json={"ids": [note_id]}, headers=H(sara["token"]))
        assert r.json() == {"delivered": 1}

    frame, _ = _first_frame_after(port, f"/api/v1/p/{pid}/inbox/stream", H(sara["token"]), deliver)
    assert frame["event"] == "read"
    assert json.loads(frame["data"]) == {"ids": [note_id]}
    assert _read_sse(port, f"/api/v1/p/{pid}/inbox/stream?token=bad", 1)[0] == 401


def test_workspace_api(client, proj):
    pid, toks = proj["pid"], proj["tok"]
    body = {
        "branch": "sara/vat",
        "root": "/s",
        "files": {"billing/invoice.py": {"ranges": [[45, 59]], "symbols": ["compute_tax"], "base_blob": "b"}},
    }
    r = client.put(f"/api/v1/p/{pid}/workspaces/laptop", json=body, headers=H(toks["sara"]))
    assert r.status_code == 200, r.text
    assert r.json()["risks"] == []
    body["files"]["billing/invoice.py"]["ranges"] = [[40, 61]]
    r = client.put(f"/api/v1/p/{pid}/workspaces/desk", json=body | {"root": "/a"}, headers=H(toks["aref"]))
    assert [x["kind"] for x in r.json()["risks"]] == ["lines"]
    risks = client.get(f"/api/v1/p/{pid}/merge-risks", headers=H(toks["sara"])).json()
    assert [x["member"] for x in risks] == ["aref"]
    assert len(client.get(f"/api/v1/p/{pid}/workspaces", headers=H(toks["mike"])).json()) == 2
    bad = {"files": {"x": {"ranges": [[0, 1]]}}}
    assert client.put(f"/api/v1/p/{pid}/workspaces/k", json=bad, headers=H(toks["sara"])).status_code == 422
    assert client.delete(f"/api/v1/p/{pid}/workspaces/laptop", headers=H(toks["sara"])).json() == {"removed": 1}
    assert client.get(f"/api/v1/p/{pid}/merge-risks", headers=H(toks["sara"])).json() == []


def _post(port: int, path: str, token: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", path, body="{}", headers={**H(token), "Content-Type": "application/json"})
    resp = conn.getresponse()
    body = json.loads(resp.read() or b"{}")
    conn.close()
    return resp.status, body


def test_stream_tickets_keep_tokens_out_of_urls_and_work_once(live_server):
    app, port = live_server
    svc = app.state.ensemble
    out = svc.projects.create("acme", admin_name="aref")
    pid, tok = out["project"]["id"], out["admin_token"]
    other = svc.projects.create("other", admin_name="eve")

    status, body = _post(port, f"/api/v1/p/{pid}/stream-ticket", tok)
    assert status == 200
    ticket = body["ticket"]
    assert tok not in ticket
    assert body["expires_in"] == 60
    status, frames = _read_sse(port, f"/api/v1/p/{pid}/inbox/stream?ticket={ticket}&after=0", 1)
    assert status == 200
    assert frames[0]["event"] == "ready"
    # single use, and only for its own project
    assert _read_sse(port, f"/api/v1/p/{pid}/inbox/stream?ticket={ticket}", 1)[0] == 401
    _, body = _post(port, f"/api/v1/p/{pid}/stream-ticket", tok)
    assert _read_sse(port, f"/api/v1/p/{other['project']['id']}/stream?ticket={body['ticket']}", 1)[0] == 401
    assert _read_sse(port, f"/api/v1/p/{pid}/stream?ticket=stk_made_up", 1)[0] == 401


def test_open_streams_close_when_their_token_is_rotated_or_revoked(live_server):
    app, port = live_server
    svc = app.state.ensemble
    out = svc.projects.create("acme", admin_name="aref")
    pid = out["project"]["id"]
    aref = svc.projects.authenticate(pid, out["admin_token"])
    sara = svc.projects.join(pid, out["join_code"], "sara")

    frame, _ = _first_frame_after(
        port, f"/api/v1/p/{pid}/stream", H(sara["token"]), lambda: svc.projects.rotate_token(sara["member"])
    )
    assert frame["event"] == "revoked"

    fresh = svc.projects.rotate_token(sara["member"])
    _, body = _post(port, f"/api/v1/p/{pid}/stream-ticket", fresh)
    frame, _ = _first_frame_after(
        port, f"/api/v1/p/{pid}/inbox/stream?ticket={body['ticket']}", {}, lambda: svc.projects.revoke(aref, "sara")
    )
    assert frame["event"] == "revoked"


def _fake_claude(tmp_path, reply: dict, exit_code: int = 0):
    """A stand-in `claude` CLI that records its argv and prints *reply* as its JSON result."""
    script = tmp_path / "claude"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys, pathlib\n"
        f"pathlib.Path({str(tmp_path / 'argv.json')!r}).write_text(json.dumps(sys.argv[1:]))\n"
        f"print(json.dumps({reply!r}))\n"
        f"sys.exit({exit_code})\n"
    )
    script.chmod(0o755)
    return script


def test_claude_code_judge_asks_the_cli_with_no_tools(tmp_path):
    verdict = {"overlaps": [{"intent_id": "o1", "severity": "high", "reason": "same token format"}]}
    script = _fake_claude(tmp_path, {"is_error": False, "structured_output": verdict})
    j = semantic.ClaudeCodeJudge(str(script), model="test-model")
    assert semantic.is_slow(j)
    assert j(INTENT, OTHERS) == [
        {"intent_id": "o1", "severity": "high", "reason": "same token format", "source": "claude"}
    ]
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert argv[argv.index("--tools") + 1] == ""  # teammates' text reaches a model with nothing to run
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--model") + 1] == "test-model"
    assert json.loads(argv[argv.index("-p") + 1])["existing_work"][0]["id"] == "o1"


def test_claude_code_judge_falls_back_to_lexical_when_the_cli_fails(tmp_path):
    script = _fake_claude(tmp_path, {"is_error": True, "result": "usage limit"}, exit_code=1)
    j = semantic.ClaudeCodeJudge(str(script))
    assert all(o["source"] == "lexical" for o in j(INTENT, OTHERS))


def test_claude_code_judge_is_opt_in(monkeypatch, tmp_path):
    script = _fake_claude(tmp_path, {})
    monkeypatch.setenv("ENSEMBLE_CLAUDE_BIN", str(script))
    monkeypatch.setenv("ENSEMBLE_SEMANTIC", "auto")
    monkeypatch.setattr(semantic.os.path, "isdir", lambda p: False)
    assert default_judge() is lexical_judge  # a person's Claude Code login is never used unasked
    monkeypatch.setenv("ENSEMBLE_SEMANTIC", "claude-code")
    assert isinstance(default_judge(), semantic.ClaudeCodeJudge)
    monkeypatch.delenv("ENSEMBLE_CLAUDE_BIN")
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    assert default_judge() is lexical_judge


def test_alert_channels_over_http(client, proj):
    b, tok = proj["base"], proj["tok"]
    url = "https://hooks.slack.com/services/T0/B0/secretsecret9876"
    assert client.put(b + "/alerts/slack", json={"url": url}, headers=H(tok["sara"])).status_code == 403
    assert client.put(b + "/alerts/teams", json={"url": url}, headers=H(tok["aref"])).status_code == 422
    r = client.put(b + "/alerts/slack", json={"url": url, "min_severity": "medium"}, headers=H(tok["aref"]))
    assert r.status_code == 200
    assert r.json()["url"] == "https://hooks.slack.com/services/…9876"
    listed = client.get(b + "/alerts", headers=H(tok["aref"])).json()
    assert [(a["channel"], a["min_severity"]) for a in listed] == [("slack", "medium")]
    assert "secretsecret" not in str(listed)
    assert client.delete(b + "/alerts/slack", headers=H(tok["aref"])).json() == {"removed": True}


def test_a_prompt_starts_an_inferred_intent_for_a_model_judge(tmp_path):
    """POST /sessions and /heartbeat with a focus hand it to the intents, so a model judge compares the
    work before the agent edits anything (the word-matching judge doesn't: see test_inferred_intents)."""
    from ensemble.server.services import Ensemble
    from ensemble.server.storage.database import Database

    def judge(intent, others):
        return []

    judge.slow = True
    svc = Ensemble(Database(str(tmp_path / "j.db")), judge=judge, background=lambda task: None)
    app = create_app(service=svc, admin_token=ADM)
    with TestClient(app) as client:
        out = client.post("/api/v1/admin/projects", json={"name": "p", "admin_name": "aref"}, headers=H(ADM)).json()
        pid, tok = out["project"]["id"], out["admin_token"]
        base = f"/api/v1/p/{pid}"
        sid = client.post(
            f"{base}/sessions", json={"external_id": "x", "cwd": "/w", "focus": "Fix the receipts"}, headers=H(tok)
        ).json()["id"]
        titles = lambda: [i["title"] for i in client.get(f"{base}/intents", headers=H(tok)).json()]  # noqa: E731
        assert titles() == ["Fix the receipts"]
        client.post(f"{base}/sessions/{sid}/heartbeat", json={"focus": "Now the invoices"}, headers=H(tok))
        assert titles() == ["Now the invoices"]
