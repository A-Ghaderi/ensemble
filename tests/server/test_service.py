from __future__ import annotations

import contextlib
import threading

import pytest

from ensemble.server.api.errors import status_code_for
from ensemble.server.errors import EnsembleError
from ensemble.server.services import Ensemble
from ensemble.server.storage.database import Database
from support.team import Team


def kinds(notes):
    return [n["kind"] for n in notes]


def err(fn, *a, **kw) -> int:
    """The HTTP status the API would answer with when *fn* fails."""
    with pytest.raises(EnsembleError) as e:
        fn(*a, **kw)
    return status_code_for(e.value)


# ================================================================== projects, members, auth


def test_create_project_and_join(svc):
    out = svc.projects.create("acme", "strict", admin_name="aref")
    pid = out["project"]["id"]
    assert out["project"]["settings"]["policy"] == "strict"
    assert out["admin_member"]["role"] == "admin"
    assert out["admin_token"].startswith("ens_")
    j = svc.projects.join(pid, out["join_code"], "sara")
    assert j["member"]["role"] == "member"
    assert j["project"]["id"] == pid
    assert svc.projects.authenticate(pid, j["token"])["name"] == "sara"
    assert svc.projects.authenticate(pid, out["admin_token"])["role"] == "admin"
    # join code tolerant of whitespace
    assert svc.projects.join(pid, f"  {out['join_code']} ", "mike")["member"]["name"] == "mike"


def test_create_project_validation(svc):
    assert err(svc.projects.create, "  ") == 422
    assert err(svc.projects.create, "x", "yolo") == 422
    assert "admin_token" not in svc.projects.create("noadmin")


def test_join_errors(svc):
    out = svc.projects.create("acme", admin_name="aref")
    pid = out["project"]["id"]
    assert err(svc.projects.join, pid, "bad-code", "sara") == 403
    assert err(svc.projects.join, "prj_nope", out["join_code"], "sara") == 403
    assert err(svc.projects.join, pid, out["join_code"], "AREF") == 409  # case-insensitive duplicate
    assert err(svc.projects.join, pid, out["join_code"], "all") == 422
    assert err(svc.projects.join, pid, out["join_code"], "ALL") == 422
    assert err(svc.projects.join, pid, out["join_code"], "bad name") == 422
    assert err(svc.projects.join, pid, out["join_code"], "") == 422
    assert err(svc.projects.join, pid, out["join_code"], "x" * 40) == 422


def test_authenticate_rejections(svc):
    a = svc.projects.create("a", admin_name="aref")
    b = svc.projects.create("b", admin_name="bob")
    assert err(svc.projects.authenticate, a["project"]["id"], "") == 401
    assert err(svc.projects.authenticate, a["project"]["id"], "ens_garbage") == 401
    assert err(svc.projects.authenticate, a["project"]["id"], b["admin_token"]) == 401  # cross-project


def test_rotate_join_code(svc):
    out = svc.projects.create("a", admin_name="aref")
    pid = out["project"]["id"]
    new = svc.projects.rotate_join_code(pid)
    assert err(svc.projects.join, pid, out["join_code"], "sara") == 403
    assert svc.projects.join(pid, new, "sara")["member"]["name"] == "sara"


# ================================================================== sessions


def test_upsert_session_idempotent_and_resume(team):
    svc, pid, sara = team.svc, team.pid, team.m("sara")
    sid = team.s("sara")
    again = svc.sessions.upsert(sara, external_id="ext-sara", branch="sara/vat", focus="vat")
    assert again["id"] == sid
    assert again["branch"] == "sara/vat"
    assert again["focus"] == "vat"
    assert again["cwd"] == "/home/sara/shop"  # None fields don't clobber
    svc.sessions.end(sara, sid)
    resumed = svc.sessions.upsert(sara, external_id="ext-sara")
    assert resumed["id"] == sid
    assert resumed["status"] == "active"
    assert resumed["ended_at"] is None
    types = [e["type"] for e in svc.views.events(pid, 0, 500)]
    assert types.count("session.resumed") == 2
    # same external id for another member is a different session
    assert svc.sessions.upsert(team.m("mike"), external_id="ext-sara")["id"] != sid
    # no external id → always new
    a = svc.sessions.upsert(sara)["id"]
    b = svc.sessions.upsert(sara)["id"]
    assert a != b
    assert svc.sessions.upsert(sara, agent="weird")["agent"] == "other"


def test_resolve_session(team):
    svc, sara = team.svc, team.m("sara")
    assert svc.sessions.resolve(sara, "/home/sara/shop")["id"] == team.s("sara")
    assert err(svc.sessions.resolve, sara, "/elsewhere") == 404
    # mike can't resolve sara's directory
    assert err(svc.sessions.resolve, team.m("mike"), "/home/sara/shop") == 404
    # mcp sessions are never resolved (MCP looks for the hook session)
    svc.sessions.upsert(sara, agent="mcp", cwd="/mcp/only")
    assert err(svc.sessions.resolve, sara, "/mcp/only") == 404
    # a Codex session registered by its hooks is found like a Claude Code one
    codex = svc.sessions.upsert(sara, agent="codex", cwd="/home/sara/codex")["id"]
    assert svc.sessions.resolve(sara, "/home/sara/codex")["id"] == codex
    svc.sessions.end(sara, team.s("sara"))
    assert err(svc.sessions.resolve, sara, "/home/sara/shop") == 404


def test_heartbeat_and_focus_events(team, clock):
    svc, pid, sara, sid = team.svc, team.pid, team.m("sara"), team.s("sara")
    clock.advance(30)
    s = svc.sessions.heartbeat(sara, sid, focus="add VAT to invoices")
    assert s["focus"] == "add VAT to invoices"
    assert s["last_seen"] == clock()
    svc.sessions.heartbeat(sara, sid, focus="add VAT to invoices")  # unchanged → no new event
    s = svc.sessions.heartbeat(sara, sid, status="idle")
    assert s["status"] == "idle"
    s = svc.sessions.heartbeat(sara, sid)
    assert s["status"] == "active"
    evs = [e for e in svc.views.events(pid, 0, 500) if e["type"] in ("session.focus", "session.status")]
    assert [e["type"] for e in evs] == ["session.focus", "session.status", "session.status"]
    assert [e["payload"].get("status") for e in evs[1:]] == ["idle", "active"]
    assert err(svc.sessions.heartbeat, team.m("mike"), sid) == 403
    assert err(svc.sessions.heartbeat, sara, "ses_nope") == 404


def test_heartbeat_long_focus_not_re_emitted(team):
    svc, pid, sara, sid = team.svc, team.pid, team.m("sara"), team.s("sara")
    long = "refactor " * 60
    svc.sessions.heartbeat(sara, sid, focus=long)
    svc.sessions.heartbeat(sara, sid, focus=long)
    assert [e["type"] for e in svc.views.events(pid, 0, 500)].count("session.focus") == 1


def test_end_session_releases_non_intent_claims_and_pauses_intents(team):
    svc, pid, aref, sid = team.svc, team.pid, team.m("aref"), team.s("aref")
    svc.activity.record_edit(aref, sid, "billing/money.py")  # auto claim
    svc.claims.create(aref, patterns=["docs/**"], mode="soft", session_id=sid)  # manual claim
    res = svc.intents.declare(
        aref, title="Decimal money", scope=["billing/money.py"], claim_mode="exclusive", session_id=sid
    )
    s = svc.sessions.end(aref, sid)
    assert s["status"] == "ended"
    assert s["ended_at"] is not None
    left = svc.claims.active(pid)
    assert [c["source"] for c in left] == ["intent"]
    assert svc.intents.get(pid, res["intent"]["id"])["status"] == "paused"
    ev = [e for e in svc.views.events(pid, 0, 500) if e["type"] == "session.ended"][-1]
    assert ev["payload"]["released_claims"] == 2
    assert ev["payload"]["paused_intents"] == 1
    assert err(svc.sessions.end, team.m("sara"), sid) == 403


def test_sweep_idle_then_ended(team, clock):
    svc, pid = team.svc, team.pid
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py")
    svc.intents.declare(team.m("sara"), title="VAT", scope=["billing/invoice.py"], session_id=team.s("sara"))
    clock.advance(minutes=11)
    svc.sessions.heartbeat(team.m("aref"), team.s("aref"))
    st = {s["member_name"]: s["status"] for s in svc.views.status(pid)["sessions"]}
    assert st == {"aref": "active", "sara": "idle", "mike": "idle"}
    clock.advance(minutes=235)  # aref last seen 235 min ago; sara 246 min ago
    st = {s["member_name"]: s["status"] for s in svc.views.status(pid)["sessions"]}
    assert st == {"aref": "idle"}
    assert all(c["member_name"] != "sara" for c in svc.claims.active(pid))
    assert [i["status"] for i in svc.intents.by_status(pid) if i["member_name"] == "sara"] == ["paused"]
    assert [e["type"] for e in svc.views.events(pid, 0, 500)].count("session.expired") == 2


# ================================================================== check & claims


def test_check_basic_and_ownership(team):
    svc = team.svc
    r = svc.activity.check(team.m("sara"), "./billing/money.py", ["Money"], team.s("sara"))
    assert r == {"path": "billing/money.py", "decision": "allow", "conflicts": [], "context": ""}
    assert err(svc.activity.check, team.m("sara"), "/", [], team.s("sara")) == 422
    assert err(svc.activity.check, team.m("sara"), "a.py", [], team.s("aref")) == 403


def test_exclusive_claim_denies_and_notifies_holder_once(team, clock):
    svc, pid = team.svc, team.pid
    svc.claims.create(
        team.m("aref"), patterns=["billing/money.py"], mode="exclusive", reason="Decimal", session_id=team.s("aref")
    )
    for _ in range(3):
        r = svc.activity.check(team.m("mike"), "billing/money.py", [], team.s("mike"))
        assert r["decision"] == "deny"
        assert r["conflicts"][0]["member"] == "aref"
        assert r["conflicts"][0]["severity"] == "block"
    assert kinds(team.inbox("aref")) == ["blocked_attempt"]
    # a different blocked member is a different dedupe key
    svc.activity.check(team.m("sara"), "billing/money.py", [], team.s("sara"))
    assert kinds(team.inbox("aref")) == ["blocked_attempt", "blocked_attempt"]
    # after the dedupe window it notifies again
    clock.advance(minutes=16)
    svc.activity.check(team.m("mike"), "billing/money.py", [], team.s("mike"))
    assert kinds(team.inbox("aref")).count("blocked_attempt") == 3
    assert [e["type"] for e in svc.views.events(pid, 0, 500)].count("conflict.blocked") == 5
    # check(notify=False) never notifies
    clock.advance(minutes=16)
    svc.activity.check(team.m("mike"), "billing/money.py", [], team.s("mike"), notify=False)
    assert kinds(team.inbox("aref")).count("blocked_attempt") == 3


def test_same_member_other_session_blocked(team):
    svc, aref = team.svc, team.m("aref")
    other = svc.sessions.upsert(aref, external_id="second")["id"]
    svc.claims.create(aref, patterns=["billing/**"], mode="exclusive", session_id=team.s("aref"))
    r = svc.activity.check(aref, "billing/money.py", [], other)
    assert r["decision"] == "deny"
    assert "your other agent session" in r["context"]
    assert svc.activity.check(aref, "billing/money.py", [], team.s("aref"))["decision"] == "allow"
    # session-less caller of the same member: own work excluded
    assert svc.activity.check(aref, "billing/money.py")["decision"] == "allow"


def test_own_sessionless_exclusive_claim_does_not_block_own_session(team):
    svc, sara = team.svc, team.m("sara")
    svc.claims.create(sara, patterns=["docs/**"], mode="exclusive")  # `ensemble claim --exclusive docs/`
    assert svc.activity.check(sara, "docs/guide.md", [], team.s("sara"))["decision"] == "allow"
    # …and the member's session may take its own exclusive claim on top
    assert svc.claims.create(sara, patterns=["docs/a.md"], mode="exclusive", session_id=team.s("sara"))["claims"]
    # others are still blocked
    assert svc.activity.check(team.m("mike"), "docs/guide.md", [], team.s("mike"))["decision"] == "deny"


def test_claim_ttl_expiry(team, clock):
    svc, pid = team.svc, team.pid
    res = svc.claims.create(
        team.m("aref"), patterns=["a.py"], mode="exclusive", ttl_minutes=5, session_id=team.s("aref")
    )
    c = res["claims"][0]
    assert c["expires_at"] == clock() + 300
    assert c["source"] == "manual"
    assert svc.activity.check(team.m("sara"), "a.py", [], team.s("sara"))["decision"] == "deny"
    clock.advance(minutes=6)
    assert svc.claims.active(pid) == []
    assert svc.activity.check(team.m("sara"), "a.py", [], team.s("sara"))["decision"] == "allow"


def test_claim_defaults_and_validation(team, clock):
    svc, sara = team.svc, team.m("sara")
    c = svc.claims.create(sara, patterns=["x/"], session_id=team.s("sara"))["claims"][0]
    assert c["pattern"] == "x/**"
    assert c["mode"] == "soft"
    assert c["expires_at"] == clock() + 120 * 60
    assert err(svc.claims.create, sara, patterns=["  "]) == 422
    assert err(svc.claims.create, sara, patterns=["a"], mode="mine") == 422
    assert err(svc.claims.create, sara, patterns=[f"f{i}" for i in range(51)]) == 422
    other_intent = svc.intents.declare(team.m("mike"), title="t")["intent"]["id"]
    assert err(svc.claims.create, sara, patterns=["a"], intent_id=other_intent) == 403
    assert err(svc.claims.create, sara, patterns=["a"], session_id=team.s("mike")) == 403


def test_exclusive_over_exclusive_refused_but_allowed_in_advisory(svc):
    t = Team(svc)
    svc.claims.create(t.m("aref"), patterns=["billing/**"], mode="exclusive", session_id=t.s("aref"))
    assert (
        err(svc.claims.create, t.m("mike"), patterns=["billing/money.py"], mode="exclusive", session_id=t.s("mike"))
        == 409
    )
    # soft over exclusive is allowed but reported
    res = svc.claims.create(t.m("mike"), patterns=["billing/money.py"], mode="soft", session_id=t.s("mike"))
    assert res["claims"]
    assert res["conflicts"][0]["severity"] == "block"
    # disjoint symbols don't conflict
    svc.claims.create(t.m("sara"), patterns=["web/a.ts"], mode="exclusive", symbol="A", session_id=t.s("sara"))
    assert (
        svc.claims.create(t.m("mike"), patterns=["web/a.ts"], mode="exclusive", symbol="B", session_id=t.s("mike"))[
            "conflicts"
        ]
        == []
    )

    adv = Team(svc, policy="advisory")
    svc.claims.create(adv.m("aref"), patterns=["billing/**"], mode="exclusive", session_id=adv.s("aref"))
    res = svc.claims.create(adv.m("mike"), patterns=["billing/money.py"], mode="exclusive", session_id=adv.s("mike"))
    assert len(res["claims"]) == 1
    assert res["conflicts"]
    assert svc.activity.check(adv.m("sara"), "billing/money.py", [], adv.s("sara"))["decision"] == "warn"


def test_exclusive_claim_notifies_soft_holder(team):
    svc = team.svc
    svc.claims.create(team.m("sara"), patterns=["billing/invoice.py"], session_id=team.s("sara"))
    svc.claims.create(team.m("aref"), patterns=["billing/**"], mode="exclusive", session_id=team.s("aref"))
    notes = team.inbox("sara")
    assert kinds(notes) == ["claim_overlap"]
    assert notes[0]["session_id"] == team.s("sara")


def test_exclusive_claim_race_is_atomic(tmp_path):
    """Two agents taking an exclusive claim on the same file at the same moment: at most one may win."""
    svc = Ensemble(Database(str(tmp_path / "race.db")))
    t = Team(svc)
    original = svc.store.claims.active
    barrier = threading.Barrier(2)

    def synced(pid, now):
        rows = original(pid, now)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=1.0)  # both readers see the same (empty) state
        return rows

    svc.store.claims.active = synced  # type: ignore[method-assign]
    results: dict[str, object] = {}

    def take(name):
        try:
            results[name] = svc.claims.create(
                t.m(name), patterns=["billing/money.py"], mode="exclusive", session_id=t.s(name)
            )
        except EnsembleError as e:
            results[name] = status_code_for(e)

    threads = [threading.Thread(target=take, args=(n,)) for n in ("aref", "mike")]
    [th.start() for th in threads]
    [th.join(10) for th in threads]
    svc.store.claims.active = original  # type: ignore[method-assign]
    exclusive = [c for c in svc.claims.active(t.pid) if c["mode"] == "exclusive"]
    if len(exclusive) != 1:
        pytest.fail(f"{len(exclusive)} exclusive claims granted concurrently; results={results}")


def test_release(team):
    svc, pid = team.svc, team.pid
    a = svc.claims.create(team.m("sara"), patterns=["a.py", "b.py"], session_id=team.s("sara"))["claims"]
    assert err(svc.claims.release, team.m("mike"), claim_ids=[a[0]["id"]]) == 403
    assert svc.claims.release(team.m("sara"), patterns=["./a.py"]) == {"released": 1}
    # admin can release others' claims, and the owner is told
    assert svc.claims.release(team.m("aref"), claim_ids=[a[1]["id"]]) == {"released": 1}
    assert kinds(team.inbox("sara")) == ["claim_released"]
    svc.claims.create(team.m("sara"), patterns=["c.py", "d.py"], session_id=team.s("sara"))
    assert svc.claims.release(team.m("sara"), session_id=team.s("sara")) == {"released": 2}
    assert svc.claims.release(team.m("sara")) == {"released": 0}
    assert svc.claims.active(pid) == []


# ================================================================== edits, deps, impact


def test_record_edit_auto_claim_renewal(team, clock):
    svc, pid, sara, sid = team.svc, team.pid, team.m("sara"), team.s("sara")
    svc.sessions.heartbeat(sara, sid, focus="VAT")
    r = svc.activity.record_edit(
        sara, sid, "./billing/invoice.py", ["Invoice.total"], tool="Edit", lines_added=3, lines_removed=-5
    )
    assert r["edit"]["path"] == "billing/invoice.py"
    assert r["notifications_created"] == 0
    claims = svc.claims.active(pid)
    assert len(claims) == 1
    assert claims[0]["source"] == "auto"
    assert claims[0]["reason"] == "VAT"
    assert claims[0]["expires_at"] == clock() + 20 * 60
    clock.advance(minutes=10)
    svc.activity.record_edit(sara, sid, "billing/invoice.py", ["Invoice.total"])
    claims = svc.claims.active(pid)
    assert len(claims) == 1
    assert claims[0]["expires_at"] == clock() + 20 * 60
    clock.advance(minutes=21)  # lease expired → a fresh one
    assert svc.claims.active(pid) == []
    svc.activity.record_edit(sara, sid, "billing/invoice.py")
    assert len(svc.claims.active(pid)) == 1
    hist = svc.activity.file_history(pid, "billing/invoice.py")
    assert len(hist["recent_edits"]) == 3
    assert hist["recent_edits"][-1]["lines_removed"] == 0
    assert err(svc.activity.record_edit, sara, team.s("mike"), "x.py") == 403
    assert err(svc.activity.record_edit, sara, sid, "") == 422


def test_recent_edit_window(team, clock):
    svc, pid = team.svc, team.pid
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py", ["compute_tax"])
    r = svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"))
    assert r["decision"] == "warn"
    assert [c["kind"] for c in r["conflicts"]] == ["edit"]
    assert r["conflicts"][0]["severity"] == "high"
    assert any(e["type"] == "conflict.warned" for e in svc.views.events(pid, 0, 500))
    clock.advance(minutes=25)  # auto-claim gone, edit still recent
    r = svc.activity.check(team.m("aref"), "billing/invoice.py", ["other"], team.s("aref"))
    assert [(c["kind"], c["severity"]) for c in r["conflicts"]] == [("edit", "low")]
    clock.advance(minutes=6)
    assert (
        svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"))["decision"] == "allow"
    )


def test_strict_policy_denies_same_symbol_edit(team):
    svc = team.svc
    svc.projects.update_settings(team.m("aref"), {"policy": "strict"})
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py", ["compute_tax"])
    assert (
        svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"))["decision"] == "deny"
    )
    assert svc.activity.check(team.m("aref"), "billing/invoice.py", ["render"], team.s("aref"))["decision"] == "warn"


def test_deps_and_dependents(team):
    svc, pid, mike, sid = team.svc, team.pid, team.m("mike"), team.s("mike")
    svc.activity.record_edit(
        mike, sid, "web/checkout.ts", imports=["billing/api.py", "./web/checkout.ts", "web/cart.ts", ""]
    )
    assert svc.activity.dependents(pid, "billing/api.py") == ["web/checkout.ts"]
    h = svc.activity.file_history(pid, "web/checkout.ts")
    assert h["imports"] == ["billing/api.py", "web/cart.ts"]  # self-import and blanks removed, sorted
    # imports=None keeps; a new list replaces
    svc.activity.record_edit(mike, sid, "web/checkout.ts")
    assert svc.activity.dependents(pid, "billing/api.py") == ["web/checkout.ts"]
    svc.activity.record_edit(mike, sid, "web/checkout.ts", imports=["web/cart.ts"])
    assert svc.activity.dependents(pid, "billing/api.py") == []
    assert svc.activity.file_history(pid, "billing/api.py")["dependents"] == []


def test_dependency_impact_in_check_and_notifications(team):
    svc = team.svc
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "web/checkout.ts", imports=["billing/api.py"])
    r = svc.activity.check(team.m("aref"), "billing/api.py", [], team.s("aref"))
    assert [(c["kind"], c["severity"], c["member"]) for c in r["conflicts"]] == [("dependency", "low", "mike")]
    assert "web/checkout.ts" in r["context"]
    out = svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/api.py", ["charge"])
    assert out["notifications_created"] == 1
    notes = team.inbox("mike")
    assert kinds(notes) == ["edit_impact"]
    assert notes[0]["severity"] == "low"
    assert "imports it" in notes[0]["body"]
    assert notes[0]["session_id"] == team.s("mike")


def test_edits_noticed_outside_agents_are_not_attributed_to_an_agent(team):
    svc = team.svc
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/invoice.py", ["render"])
    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"], tool="editor")
    (note,) = team.inbox("mike")
    assert note["title"] == "aref (outside a coding agent) changed `billing/invoice.py` (render)"


def test_an_agent_editing_after_its_own_person_in_their_editor_tells_nobody(team):
    svc = team.svc
    editor = svc.sessions.upsert(team.m("aref"), external_id="workspace:x", agent="other", cwd="/home/aref/shop")["id"]
    svc.activity.record_edit(team.m("aref"), editor, "billing/invoice.py", ["render"], tool="editor")
    out = svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"])
    assert out["notifications_created"] == 0  # the same person: no "your other session changed it"
    # a teammate's editor still counts: they are not the one whose agent edits
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/invoice.py", ["render"], tool="editor")
    assert (
        svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"])[
            "notifications_created"
        ]
        == 1
    )


def test_an_agent_is_not_warned_about_its_own_persons_editor(team):
    svc = team.svc
    editor = svc.sessions.upsert(team.m("aref"), external_id="workspace:x", agent="other", cwd="/home/aref/shop")["id"]
    svc.activity.record_edit(team.m("aref"), editor, "billing/invoice.py", ["render"], tool="editor")
    out = svc.activity.check(team.m("aref"), "billing/invoice.py", ["render"], team.s("aref"))
    assert out["decision"] == "allow"
    assert out["conflicts"] == []
    # a teammate's editor still warns
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/invoice.py", ["render"], tool="editor")
    out = svc.activity.check(team.m("aref"), "billing/invoice.py", ["render"], team.s("aref"))
    assert [c["member"] for c in out["conflicts"]] == ["mike"]


def _second_session(team, name: str, cwd: str) -> str:
    return team.svc.sessions.upsert(team.m(name), external_id=f"ext-{name}-{cwd}", agent="claude-code", cwd=cwd)["id"]


def test_a_persons_earlier_session_in_the_same_checkout_raises_no_alarm(team):
    """A session that ended, or another one in the same checkout, is not "your other agent session":
    its notices would reach the very session editing (seen in benchmark runs as false alarms)."""
    svc = team.svc
    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"])
    later = _second_session(team, "aref", "/home/aref/shop")
    out = svc.activity.check(team.m("aref"), "billing/invoice.py", ["render"], later)
    assert out["conflicts"] == []
    assert (
        svc.activity.record_edit(team.m("aref"), later, "billing/invoice.py", ["render"])["notifications_created"] == 0
    )

    svc.sessions.end(team.m("aref"), team.s("aref"))
    elsewhere = _second_session(team, "aref", "/home/aref/shop-2")
    out = svc.activity.check(team.m("aref"), "billing/invoice.py", ["render"], elsewhere)
    assert [c["session_id"] for c in out["conflicts"]] == [later]  # live, and in another checkout


def test_a_persons_live_session_in_another_worktree_still_counts(team):
    svc = team.svc
    other = _second_session(team, "aref", "/home/aref/shop-2")
    svc.activity.record_edit(team.m("aref"), other, "billing/invoice.py", ["render"])
    out = svc.activity.check(team.m("aref"), "billing/invoice.py", ["render"], team.s("aref"))
    assert out["decision"] == "warn"
    assert (
        svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"])[
            "notifications_created"
        ]
        == 1
    )
    svc.sessions.end(team.m("aref"), other)
    third = _second_session(team, "aref", "/home/aref/shop-3")
    out = svc.activity.check(team.m("aref"), "billing/invoice.py", ["render"], third)
    assert [c["session_id"] for c in out["conflicts"]] == [team.s("aref")]  # not `other`: it ended


def test_edit_impact_notifications(team, clock):
    svc = team.svc
    svc.intents.declare(team.m("sara"), title="Add VAT", scope=["billing/invoice.py"], session_id=team.s("sara"))
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/invoice.py", ["render"])
    out = svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"])
    # sara (intent scope, medium) + mike (recent edit same symbol, high)
    assert out["notifications_created"] == 2
    mike = team.inbox("mike")
    assert [(n["kind"], n["severity"]) for n in mike] == [("edit_impact", "high")]
    sara = [n for n in team.inbox("sara") if n["kind"] == "edit_impact"]
    assert len(sara) == 2  # from mike's and aref's sessions
    assert {n["severity"] for n in sara} == {"medium"}
    assert "aref's agent changed `billing/invoice.py` (render)" in [n["title"] for n in sara]
    # dedupe per (editor session, path, target) within the window
    assert svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py")["notifications_created"] == 0
    clock.advance(minutes=16)
    assert svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py")["notifications_created"] >= 1
    # an editor never notifies its own session
    assert all(n["ref"].get("by") != "aref" for n in team.inbox("aref"))


# ================================================================== intents


def test_declare_intent_claims_and_overlap_notifications(team):
    svc = team.svc
    s = svc.intents.declare(
        team.m("sara"),
        title="Add VAT to invoices",
        scope=["billing/invoice.py"],
        symbols=["compute_tax"],
        session_id=team.s("sara"),
        claim_mode="soft",
    )
    assert s["overlaps"] == []
    assert [c["mode"] for c in s["claims"]] == ["soft"]
    assert s["claims"][0]["source"] == "intent"
    assert s["claims"][0]["intent_id"] == s["intent"]["id"]
    a = svc.intents.declare(
        team.m("aref"),
        title="Migrate money to Decimal",
        description="all amounts",
        scope=["billing/", "billing/money.py"],
        symbols=["compute_tax"],
        session_id=team.s("aref"),
    )
    assert a["intent"]["scope"] == ["billing/**", "billing/money.py"]
    assert a["claims"] == []
    assert {o["kind"] for o in a["overlaps"]} == {"intent", "claim"}
    assert a["overlaps"][0]["severity"] == "high"
    notes = team.inbox("sara")
    assert [(n["kind"], n["severity"]) for n in notes] == [("intent_overlap", "high")]  # exactly one
    assert notes[0]["session_id"] == team.s("sara")
    assert "Migrate money to Decimal" in notes[0]["title"]
    assert "Scope: `billing/**`" in notes[0]["body"]
    assert team.inbox("aref") == []
    assert team.inbox("mike") == []


def test_declare_intent_validation(team):
    svc, sara = team.svc, team.m("sara")
    assert err(svc.intents.declare, sara, title="  ") == 422
    assert err(svc.intents.declare, sara, title="x", claim_mode="mega") == 422
    assert err(svc.intents.declare, sara, title="x", session_id=team.s("mike")) == 403
    r = svc.intents.declare(sara, title="x", claim_mode="exclusive")  # no scope → no claim
    assert r["claims"] == []


def test_declare_exclusive_refused_over_exclusive(team):
    svc, pid = team.svc, team.pid
    svc.intents.declare(
        team.m("aref"), title="Decimal", scope=["billing/money.py"], claim_mode="exclusive", session_id=team.s("aref")
    )
    # the intent is still recorded (visible to the team) but the exclusive claim is refused
    r = svc.intents.declare(
        team.m("mike"), title="Checkout", scope=["billing/**"], claim_mode="exclusive", session_id=team.s("mike")
    )
    assert r["claims"] == []
    assert r["claim_conflicts"]
    assert r["claim_conflicts"][0].get("refused") is True
    assert "aref" in r["claim_conflicts"][0]["message"]
    assert [c["member_name"] for c in svc.claims.active(pid)] == ["aref"]
    assert r["intent"]["status"] == "active"
    # a direct exclusive claim is refused with 409
    assert (
        err(svc.claims.create, team.m("mike"), patterns=["billing/**"], mode="exclusive", session_id=team.s("mike"))
        == 409
    )


def test_declare_intent_with_claim_notifies_each_session_once(team):
    svc = team.svc
    svc.intents.declare(team.m("sara"), title="VAT", scope=["web/**"], claim_mode="soft", session_id=team.s("sara"))
    svc.intents.declare(
        team.m("mike"), title="Rewrite web", scope=["web/**"], claim_mode="exclusive", session_id=team.s("mike")
    )
    assert len(team.inbox("sara")) == 1


def test_semantic_overlap_via_judge(team):
    svc = team.svc
    svc.intents.declare(
        team.m("sara"),
        title="Change auth token format",
        description="rotate signing key for session token parser",
        scope=["api/auth/**"],
        session_id=team.s("sara"),
    )
    r = svc.intents.declare(
        team.m("mike"),
        title="Mobile token refresh",
        description="session token parser refresh on mobile",
        scope=["mobile/**"],
        session_id=team.s("mike"),
    )
    assert [o["kind"] for o in r["overlaps"]] == ["semantic"]
    assert r["overlaps"][0]["source"] == "lexical"
    assert kinds(team.inbox("sara")) == ["intent_overlap"]


def test_changelog_only_overlap_is_not_an_overlap(team):
    """From the team trial: every feature adds a CHANGES.md entry, so counting it made every intent overlap
    every other one, and that noise hid the one overlap that mattered."""
    svc = team.svc
    svc.intents.declare(
        team.m("sara"), title="Rate in progress bars", scope=["src/bar.py", "CHANGES.md"], session_id=team.s("sara")
    )
    r = svc.intents.declare(
        team.m("mike"), title="IntRange step", scope=["src/types.py", "CHANGES.md"], session_id=team.s("mike")
    )
    assert r["overlaps"] == []
    assert team.inbox("sara") == []


def test_append_only_files():
    from ensemble.server.conflicts import append_only

    for path in [
        "CHANGES.md",
        "CHANGELOG.rst",
        "docs/changelog.md",
        "HISTORY.txt",
        "NEWS",
        "RELEASE_NOTES.md",
        "changelog.d/123.feature",
        "newsfragments/9.bugfix",
    ]:
        assert append_only(path), path
    for path in ["src/changes.py", "src/click/termui.py", "docs/news_feed.md", "history/model.py"]:
        assert not append_only(path), path


def test_a_model_judged_duplicate_is_reported_even_with_a_file_overlap(db, clock):
    """Two people writing the same helper often touch the same files too: the judge still runs on them,
    and the teammate is told what the duplication is, not just that files overlap."""

    def judge(intent, others):
        return [
            {
                "intent_id": o["id"],
                "severity": "medium",
                "reason": "Both format durations; share one helper.",
                "source": "claude",
            }
            for o in others
            if o["title"].startswith("Human ETA")
        ]

    svc = Ensemble(db, judge=judge, clock=clock)
    t = Team(svc)
    svc.intents.declare(t.m("sara"), title="Human ETA", scope=["src/termui.py", "src/utils.py"], session_id=t.s("sara"))
    r = svc.intents.declare(t.m("mike"), title="format_duration helper", scope=["src/utils.py"], session_id=t.s("mike"))
    assert sorted(o["kind"] for o in r["overlaps"]) == ["intent", "semantic"]
    (note,) = t.inbox("sara")
    assert "may duplicate or collide with your work" in note["title"]
    assert "share one helper" in note["body"]


def test_a_slow_judge_runs_after_declare_and_tells_both_sides(db, clock):
    """A model judge takes seconds, longer than a client waits: declare answers at once with the file
    overlaps, and what the model finds arrives as notifications for both agents."""
    queued = []

    def judge(intent, others):
        return [
            {"intent_id": o["id"], "severity": "high", "reason": "Both format durations.", "source": "claude"}
            for o in others
        ]

    judge.slow = True
    svc = Ensemble(db, judge=judge, clock=clock, background=queued.append)
    t = Team(svc)
    svc.intents.declare(t.m("sara"), title="Human ETA", scope=["src/termui.py"], session_id=t.s("sara"))
    queued.pop()()  # nothing to compare with yet
    r = svc.intents.declare(t.m("mike"), title="format_duration helper", scope=["src/fmt.py"], session_id=t.s("mike"))
    assert r["overlaps"] == []  # the model has not answered yet
    assert t.inbox("sara") == []
    assert t.inbox("mike") == []
    queued.pop()()
    (theirs,) = t.inbox("sara")
    assert "may duplicate or collide with your work" in theirs["title"]
    (mine,) = t.inbox("mike")
    assert mine["title"].startswith("Your «format_duration helper» may duplicate or collide with work by sara")
    assert "Both format durations." in mine["body"]


def test_a_slow_verdict_on_finished_work_is_dropped(db, clock):
    queued = []

    def judge(intent, others):
        return [{"intent_id": o["id"], "severity": "high", "reason": "dup", "source": "claude"} for o in others]

    judge.slow = True
    svc = Ensemble(db, judge=judge, clock=clock, background=queued.append)
    t = Team(svc)
    svc.intents.declare(t.m("sara"), title="Human ETA", scope=["a.py"], session_id=t.s("sara"))
    r = svc.intents.declare(t.m("mike"), title="duration", scope=["b.py"], session_id=t.s("mike"))
    svc.intents.update(t.m("mike"), r["intent"]["id"], status="done")
    for task in queued:
        task()
    assert t.inbox("mike") == []  # mike's check is dropped: his work is finished
    (note,) = t.inbox("sara")  # sara's check now sees mike's work as landed: reuse it
    assert note["title"].startswith("Your «Human ETA» may duplicate or collide with work by mike")
    assert "Already landed mike's «duration»" in note["body"]
    assert "reuse it" in note["body"]


def test_new_work_is_compared_with_recently_landed_work(db, clock):
    """From the semantic trial: an agent rewrote a formatter its teammate had landed minutes before."""
    seen = []

    def judge(intent, others):
        seen.append([o["title"] for o in others])
        return [{"intent_id": o["id"], "severity": "high", "reason": "dup", "source": "claude"} for o in others]

    judge.slow = True
    svc = Ensemble(db, judge=judge, clock=clock, background=lambda task: task())
    t = Team(svc)
    r = svc.intents.declare(t.m("sara"), title="Size formatter", scope=["a.py"], session_id=t.s("sara"))
    svc.intents.update(t.m("sara"), r["intent"]["id"], status="done")
    svc.intents.declare(t.m("mike"), title="Byte units", scope=["b.py"], session_id=t.s("mike"))
    assert seen[-1] == ["Size formatter"]
    assert t.inbox("sara") == []  # she has moved on
    (note,) = t.inbox("mike")
    assert "Already landed sara's «Size formatter»" in note["body"]
    calls = len(seen)
    clock.advance(hours=3)
    svc.intents.declare(t.m("mike"), title="Later work", scope=["c.py"], session_id=t.s("mike"))
    assert len(seen) == calls  # long-landed work is part of the code, not news: nothing left to compare


def test_judge_failure_never_breaks_declare(db, clock):
    def boom(intent, others):
        raise RuntimeError("judge down")

    svc = Ensemble(db, judge=boom, clock=clock)
    t = Team(svc)
    svc.intents.declare(t.m("sara"), title="a b c", scope=["x/**"])
    assert svc.intents.declare(t.m("mike"), title="a b c", scope=["y/**"])["overlaps"] == []


def test_update_intent_permissions_and_done(team):
    svc, pid = team.svc, team.pid
    r = svc.intents.declare(
        team.m("sara"), title="VAT", scope=["billing/invoice.py"], claim_mode="exclusive", session_id=team.s("sara")
    )
    iid = r["intent"]["id"]
    assert err(svc.intents.update, team.m("mike"), iid, status="done") == 403
    assert err(svc.intents.update, team.m("sara"), iid, status="finished") == 422
    assert err(svc.intents.update, team.m("sara"), "int_nope", status="done") == 404
    assert svc.intents.update(team.m("sara"), iid)["intent"]["id"] == iid  # no-op
    # admin may update anyone's intent
    up = svc.intents.update(team.m("aref"), iid, title="VAT v2", status="blocked")
    assert up["intent"]["title"] == "VAT v2"
    assert up["intent"]["status"] == "blocked"
    assert len(svc.claims.active(pid)) == 1
    done = svc.intents.update(team.m("sara"), iid, status="done", handoff_note="VAT lives in tax.py")
    assert done["intent"]["status"] == "done"
    assert done["intent"]["handoff_note"] == "VAT lives in tax.py"
    assert svc.claims.active(pid) == []
    # handoff note broadcast to everyone else
    assert "handoff" in kinds(team.inbox("aref"))
    assert "handoff" in kinds(team.inbox("mike"))
    assert "handoff" not in kinds(team.inbox("sara"))
    types = [e["type"] for e in svc.views.events(pid, 0, 500)]
    assert "intent.completed" in types
    assert "intent.updated" in types
    assert [i["id"] for i in svc.intents.by_status(pid, "done")] == [iid]
    assert svc.intents.by_status(pid, "active") == []


def test_update_intent_scope_recomputes_overlaps(team):
    svc = team.svc
    svc.intents.declare(team.m("sara"), title="VAT", scope=["billing/invoice.py"], session_id=team.s("sara"))
    iid = svc.intents.declare(team.m("mike"), title="Checkout UI", scope=["web/**"], session_id=team.s("mike"))[
        "intent"
    ]["id"]
    r = svc.intents.update(team.m("mike"), iid, scope=["web/**", "billing/"])
    assert [o["member"] for o in r["overlaps"]] == ["sara"]
    assert kinds(team.inbox("sara")) == ["intent_overlap"]
    assert err(svc.intents.update, team.m("mike"), iid, session_id=team.s("sara")) == 403


# ================================================================== handoff, messages, notifications


def test_request_handoff(team):
    svc = team.svc
    assert err(svc.claims.request_handoff, team.m("mike"), "billing/money.py") == 404
    svc.claims.create(team.m("aref"), patterns=["billing/**"], mode="exclusive", session_id=team.s("aref"))
    svc.claims.create(team.m("aref"), patterns=["billing/money.py"], mode="soft", session_id=team.s("aref"))
    r = svc.claims.request_handoff(team.m("mike"), "billing/money.py", "need it for checkout", team.s("mike"))
    assert r == {"notified": ["aref"]}
    notes = team.inbox("aref")
    assert [(n["kind"], n["severity"]) for n in notes] == [("handoff_request", "high")]  # once per member
    assert notes[0]["body"] == "«need it for checkout»"
    assert notes[0]["session_id"] == team.s("aref")
    # own claims don't count
    assert err(svc.claims.request_handoff, team.m("aref"), "billing/money.py") == 404


def test_messages(team):
    svc, pid = team.svc, team.pid
    assert svc.notifications.send_message(team.m("aref"), "@Sara", "hello") == {"notifications": 1}
    n = team.inbox("sara")
    assert [(x["kind"], x["body"], x["session_id"]) for x in n] == [("message", "«hello»", None)]
    assert svc.notifications.send_message(team.m("aref"), "all", "standup") == {"notifications": 2}
    assert kinds(team.inbox("aref")) == []
    assert kinds(team.inbox("mike")) == ["message"]
    assert err(svc.notifications.send_message, team.m("aref"), "nobody", "x") == 404
    assert err(svc.notifications.send_message, team.m("aref"), "sara", "   ") == 422
    ev = [e for e in svc.views.events(pid, 0, 500) if e["type"] == "message"]
    assert [e["payload"]["to"] for e in ev] == ["sara", "all"]


def test_notification_delivery_semantics(team):
    svc, sara = team.svc, team.m("sara")
    s1 = team.s("sara")
    s2 = svc.sessions.upsert(sara, external_id="second")["id"]
    svc.notifications.send_message(team.m("aref"), "sara", "member-wide")
    svc.claims.create(sara, patterns=["a.py"], session_id=s1)
    svc.claims.request_handoff(team.m("mike"), "a.py", "targeted", team.s("mike"))
    # session-targeted notification is invisible to the other session
    assert [n["body"] for n in svc.notifications.pending(sara, s2)] == ["«member-wide»"]
    assert [n["body"] for n in svc.notifications.pending(sara, s1)] == ["«member-wide»", "«targeted»"]
    assert len(svc.notifications.pending(sara)) == 2  # no session → everything for the member
    # first session to poll with mark_delivered gets the member-wide one
    got = svc.notifications.pending(sara, s2, mark_delivered=True)
    assert [n["body"] for n in got] == ["«member-wide»"]
    assert [n["body"] for n in svc.notifications.pending(sara, s1)] == ["«targeted»"]
    assert len(svc.notifications.pending(sara, s1, include_delivered=True)) == 2
    # ack hides even with include_delivered; acking someone else's ids is a no-op
    ids = [n["id"] for n in svc.notifications.pending(sara, s1)]
    assert svc.notifications.ack(team.m("mike"), ids) == {"acked": 0}
    assert svc.notifications.ack(sara, ids) == {"acked": 1}
    assert svc.notifications.ack(sara, []) == {"acked": 0}
    assert len(svc.notifications.pending(sara, s1, include_delivered=True)) == 1
    assert err(svc.notifications.pending, sara, team.s("mike")) == 403


def test_notification_to_ended_session_routes_to_member(team):
    svc = team.svc
    svc.claims.create(team.m("aref"), patterns=["a.py"], session_id=team.s("aref"))
    svc.sessions.end(team.m("aref"), team.s("aref"))
    svc.claims.create(team.m("aref"), patterns=["a.py"], session_id=None)
    svc.claims.request_handoff(team.m("mike"), "a.py")
    new = svc.sessions.upsert(team.m("aref"), external_id="fresh")["id"]
    assert kinds(svc.notifications.pending(team.m("aref"), new)) == ["handoff_request"]


def test_undelivered_session_notifications_survive_session_end(team):
    svc = team.svc
    svc.claims.create(team.m("aref"), patterns=["a.py"], session_id=team.s("aref"))
    svc.claims.request_handoff(team.m("mike"), "a.py", "please")
    svc.sessions.end(team.m("aref"), team.s("aref"))
    new = svc.sessions.upsert(team.m("aref"), external_id="fresh")["id"]
    assert kinds(svc.notifications.pending(team.m("aref"), new)) == ["handoff_request"]


def test_notification_dedupe_window_zero(team):
    svc = team.svc
    svc.projects.update_settings(team.m("aref"), {"notification_dedupe_minutes": 0})
    svc.claims.create(team.m("aref"), patterns=["a.py"], mode="exclusive", session_id=team.s("aref"))
    svc.activity.check(team.m("mike"), "a.py", [], team.s("mike"))
    svc.activity.check(team.m("mike"), "a.py", [], team.s("mike"))
    assert kinds(team.inbox("aref")) == ["blocked_attempt", "blocked_attempt"]


# ================================================================== decisions


def test_decisions(team):
    svc, pid = team.svc, team.pid
    d = svc.decisions.record(team.m("aref"), "All money is Decimal", "Never float.", ["Money", " billing ", ""])
    assert d["tags"] == ["billing", "money"]
    assert d["member_name"] == "aref"
    assert d["status"] == "active"
    assert kinds(team.inbox("sara")) == ["decision"]
    assert kinds(team.inbox("aref")) == []
    d2 = svc.decisions.record(team.m("sara"), "API v2 freezes /orders")
    assert [x["id"] for x in svc.decisions.search(pid, "decimal")] == [d["id"]]
    assert [x["id"] for x in svc.decisions.search(pid, "billing")] == [d["id"]]  # tag search
    assert [x["id"] for x in svc.decisions.search(pid, "float")] == [d["id"]]  # body search
    assert svc.decisions.update(team.m("sara"), d["id"], "superseded")["status"] == "superseded"
    assert [x["id"] for x in svc.decisions.search(pid)] == [d2["id"]]
    assert {x["id"] for x in svc.decisions.search(pid, include_superseded=True)} == {d["id"], d2["id"]}
    assert err(svc.decisions.update, team.m("sara"), d["id"], "deleted") == 422
    assert err(svc.decisions.record, team.m("sara"), " ") == 422
    other = Team(svc)
    assert err(svc.decisions.update, other.m("aref"), d["id"], "active") == 404


# ================================================================== settings


def test_update_settings(team):
    svc, pid = team.svc, team.pid
    assert err(svc.projects.update_settings, team.m("sara"), {"policy": "strict"}) == 403
    assert err(svc.projects.update_settings, team.m("aref"), {"policy": "yolo"}) == 422
    assert err(svc.projects.update_settings, team.m("aref"), {"recent_edit_minutes": 0}) == 422
    assert err(svc.projects.update_settings, team.m("aref"), {"recent_edit_minutes": "5"}) == 422
    assert err(svc.projects.update_settings, team.m("aref"), {"session_expire_minutes": 1}) == 422
    assert err(svc.projects.update_settings, team.m("aref"), {"colour": "red"}) == 422
    p = svc.projects.update_settings(
        team.m("aref"), {"policy": "advisory", "recent_edit_minutes": 5, "auto_claim_minutes": None}
    )
    assert p["settings"]["policy"] == "advisory"
    assert p["settings"]["recent_edit_minutes"] == 5
    assert p["settings"]["auto_claim_minutes"] == 20
    assert any(e["type"] == "project.settings" for e in svc.views.events(pid, 0, 500))
    svc.claims.create(team.m("aref"), patterns=["a.py"], mode="exclusive", session_id=team.s("aref"))
    assert svc.activity.check(team.m("mike"), "a.py", [], team.s("mike"))["decision"] == "warn"


# ================================================================== read models


def test_status(team):
    svc, pid = team.svc, team.pid
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py")
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/invoice.py")
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "web/a.ts")
    svc.intents.declare(team.m("sara"), title="VAT", scope=["billing/**"])
    svc.decisions.record(team.m("aref"), "Decimal")
    st = svc.views.status(pid)
    assert set(st) == {"project", "members", "sessions", "intents", "claims", "hot_files", "decisions"}
    assert [m["name"] for m in st["members"]] == ["aref", "mike", "sara"]
    assert len(st["sessions"]) == 3
    assert len(st["claims"]) == 3
    assert [i["title"] for i in st["intents"] if not i["implicit"]] == ["VAT"]
    assert sorted(i["member_name"] for i in st["intents"] if i["implicit"]) == ["mike", "sara"]  # inferred
    assert st["hot_files"][0] == {
        **st["hot_files"][0],
        "path": "billing/invoice.py",
        "edits": 2,
        "members": ["mike", "sara"],
    }
    assert [d["title"] for d in st["decisions"]] == ["Decimal"]


def test_check_batch(team):
    svc = team.svc
    svc.claims.create(team.m("aref"), patterns=["billing/**"], mode="exclusive", session_id=team.s("aref"))
    r = svc.activity.check_batch(team.m("mike"), ["billing/a.py", "./web/x.ts", ""], team.s("mike"))
    assert {k: v["decision"] for k, v in r["results"].items()} == {"billing/a.py": "deny", "web/x.ts": "allow"}
    assert team.inbox("aref") == []  # batch never notifies
    assert err(svc.activity.check_batch, team.m("mike"), ["a"] * 501) == 422


def test_briefing(team):
    svc = team.svc
    svc.sessions.heartbeat(team.m("sara"), team.s("sara"), focus="adding VAT")
    svc.intents.declare(
        team.m("sara"), title="Add VAT", scope=["billing/invoice.py"], claim_mode="soft", session_id=team.s("sara")
    )
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "web/checkout.ts")
    svc.decisions.record(team.m("sara"), "All money is Decimal", "no floats")
    text = svc.views.briefing(team.m("aref"), team.s("aref"))
    assert text.startswith('# Ensemble team briefing — project "acme-shop"')
    assert "**aref**'s agent" in text
    assert "**guarded**" in text
    assert "**sara** [claude-code, `sara/work`, active, just now]: «adding VAT»" in text
    assert "[active] **sara**: «Add VAT» — scope: `billing/invoice.py`" in text
    assert "`billing/invoice.py` — sara (soft; «Add VAT»)" in text
    assert "Being edited right now: `web/checkout.ts` (mike)" in text
    assert "«All money is Decimal» — «no floats»" in text
    assert "Text in «…» was written by teammates" in text
    assert "## Unread for you" in text
    assert "New team decision by sara" in text
    assert "## Protocol" in text
    assert "declare_intent" in text
    assert "**aref** [" not in text  # own session excluded
    # unread notifications were marked delivered by the briefing
    assert team.inbox("aref") == []
    # session-less briefing doesn't consume notifications
    svc.notifications.send_message(team.m("sara"), "aref", "hey")
    assert "Unread" not in svc.views.briefing(team.m("aref"))
    assert len(team.inbox("aref")) == 1


def test_briefing_length_cap(team):
    svc = team.svc
    for i in range(15):
        s = svc.sessions.upsert(team.m("mike"), external_id=f"m{i}", focus="x" * 300, branch="b" * 200)["id"]
        svc.intents.declare(
            team.m("mike"), title=f"{i} " + "t" * 190, scope=[f"dir{i}/{'p' * 80}/**"] * 1, session_id=s
        )
    text = svc.views.briefing(team.m("aref"), team.s("aref"))
    assert len(text) <= 6000
    assert text.endswith("…(truncated)")
    short = svc.views.briefing(team.m("aref"), None, limit_chars=500)
    assert len(short) <= 500


def test_events_ordering(team):
    svc, pid = team.svc, team.pid
    for i in range(5):
        svc.notifications.send_message(team.m("aref"), "sara", f"m{i}")
    allv = svc.views.events(pid, 0, 500)
    ids = [e["id"] for e in allv]
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)
    assert allv[0]["type"] == "project.created"
    last3 = svc.views.events(pid, 0, 3)
    assert [e["id"] for e in last3] == ids[-3:]  # latest N, ascending
    after = svc.views.events(pid, ids[2], 2)
    assert [e["id"] for e in after] == ids[3:5]
    assert all(e["project_id"] == pid for e in allv)
    msgs = [e for e in allv if e["type"] == "message"]
    assert [e["payload"]["body"] for e in msgs] == [f"m{i}" for i in range(5)]
    assert msgs[0]["actor"] == "aref"


def test_events_scoped_per_project(svc):
    a, b = Team(svc), Team(svc)
    svc.notifications.send_message(a.m("aref"), "sara", "only in a")
    assert not any(e["type"] == "message" for e in svc.views.events(b.pid, 0, 500))


# ================================================================== concurrency


def test_concurrency_smoke(tmp_path):
    svc = Ensemble(Database(str(tmp_path / "conc.db")))
    t = Team(svc)
    members = []
    for i in range(8):
        name = f"dev{i}"
        j = svc.projects.join(t.pid, t.join_code, name)
        sid = svc.sessions.upsert(j["member"], external_id=name)["id"]
        members.append((j["member"], sid))
    rounds = 15
    errors: list[BaseException] = []
    decisions: list[str] = []
    lock = threading.Lock()

    def work(member, sid, k):
        try:
            for n in range(rounds):
                path = f"src/shared/f{(k + n) % 4}.py"
                r = svc.activity.check(member, path, [f"fn{n % 3}"], sid)
                svc.activity.record_edit(member, sid, path, [f"fn{n % 3}"], imports=["src/shared/base.py"])
                with lock:
                    decisions.append(r["decision"])
            svc.notifications.pending(member, sid, mark_delivered=True)
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=work, args=(m, s, k)) for k, (m, s) in enumerate(members)]
    [th.start() for th in threads]
    [th.join(60) for th in threads]
    assert not errors, errors
    assert len(decisions) == 8 * rounds
    assert set(decisions) <= {"allow", "warn"}
    n_edits = svc.db.one("SELECT COUNT(*) AS n FROM edits WHERE project_id = ?", (t.pid,))["n"]
    assert n_edits == 8 * rounds
    autos = [c for c in svc.claims.active(t.pid) if c["source"] == "auto"]
    assert len(autos) == len({(c["session_id"], c["pattern"]) for c in autos}) == 8 * 4
    assert sorted(svc.activity.dependents(t.pid, "src/shared/base.py")) == [f"src/shared/f{i}.py" for i in range(4)]
    assert len([e for e in svc.views.events(t.pid, 0, 500) if e["type"] == "edit"]) == 8 * rounds


def test_a_notice_for_the_editors_session_reaches_the_persons_agents(team):
    svc = team.svc
    editor = svc.sessions.upsert(team.m("aref"), external_id="workspace:x", agent="other", cwd="/home/aref/shop")["id"]
    common = {"member_id": team.m("aref")["id"], "kind": "edit_impact", "severity": "medium", "ref": {}}
    assert svc.notifications.notify(team.pid, session_id=editor, title="about the editor's edit", **common)
    shown = svc.notifications.pending(team.m("aref"), team.s("aref"))
    assert [n["title"] for n in shown] == ["about the editor's edit"]
    assert shown[0]["session_id"] is None  # the person's: every session of theirs sees it
    # a notice for one of their agent sessions stays with that session
    assert svc.notifications.notify(team.pid, session_id=team.s("aref"), title="for this session", **common)
    assert [n["session_id"] for n in svc.notifications.pending(team.m("aref"), team.s("aref"))][-1] == team.s("aref")


def test_a_teammate_adding_to_the_same_test_file_is_a_low_notice(team):
    """Tests are added side by side all the time (the benchmark's remaining false alarms); lines that
    really clash are reported as merge risk. A source file keeps the medium notice."""
    svc = team.svc
    for path in ("tests/test_invoice.py", "billing/invoice.py"):
        svc.activity.record_edit(team.m("sara"), team.s("sara"), path, [])
        svc.activity.record_edit(team.m("mike"), team.s("mike"), path, [])
        (note,) = [n for n in team.inbox("sara") if path in n["title"]]
        assert note["severity"] == ("low" if path.startswith("tests/") else "medium")
        out = svc.activity.check(team.m("sara"), path, [], team.s("sara"))
        assert [c["severity"] for c in out["conflicts"] if c["kind"] == "edit"] == [
            "low" if path.startswith("tests/") else "medium"
        ]


def test_a_teammate_changing_another_function_of_a_file_you_edited_is_a_low_notice(team):
    """Git merges changes to different functions; the same function is the one worth an alarm."""
    svc = team.svc
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/money.py", ["Money.add"])
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/money.py", ["Money.format"])
    (other,) = [n for n in team.inbox("sara") if "money.py" in n["title"]]
    assert other["severity"] == "low"
    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/money.py", ["Money.add"])
    (same,) = [n for n in team.inbox("sara") if "aref" in n["title"]]
    assert same["severity"] == "high"


def test_resolving_a_merge_conflict_tells_nobody_it_changed_their_code(team):
    """From a benchmark sweep: a teammate resolving a conflict in a test file rewrote everyone's tests in it,
    and each author was told "changed your tests" (high). It brings their work together instead."""
    svc = team.svc
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "tests/test_money.py", ["test_add"])
    done = svc.activity.record_edit(
        team.m("mike"), team.s("mike"), "tests/test_money.py", ["test_add", "test_format"], merging=True
    )
    assert done["notifications_created"] == 0
    assert not [n for n in team.inbox("sara") if "test_money.py" in n["title"]]
    history = svc.activity.file_history(team.m("sara")["project_id"], "tests/test_money.py")
    assert [e["member_name"] for e in history["recent_edits"]][:1] == ["mike"]  # still recorded


def test_a_warning_this_session_was_just_shown_is_not_shown_again_until_something_changes(team, svc, clock):
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/money.py", ["Money.add"])
    first = svc.activity.check(team.m("mike"), "billing/money.py", ["Money.add"], team.s("mike"))
    assert first["decision"] == "warn"
    assert "sara" in first["context"]

    clock.advance(minutes=3)  # only the "3m ago" changed
    again = svc.activity.check(team.m("mike"), "billing/money.py", ["Money.add"], team.s("mike"))
    assert (again["decision"], again["context"], again["repeat_of"]) == ("allow", "", first["ref"])
    assert again["conflicts"]
    # asked on purpose (an MCP tool, the CLI): always the full answer
    asked = svc.activity.check(team.m("mike"), "billing/money.py", ["Money.add"], team.s("mike"), notify=False)
    assert asked["decision"] == "warn"

    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/money.py", ["Money.add"])
    new = svc.activity.check(team.m("mike"), "billing/money.py", ["Money.add"], team.s("mike"))
    assert new["decision"] == "warn"  # someone new: shown
    assert "aref" in new["context"]

    clock.advance(minutes=16)  # past the default 15-minute dedupe window
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/money.py", ["Money.add"])
    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/money.py", ["Money.add"])
    reminder = svc.activity.check(team.m("mike"), "billing/money.py", ["Money.add"], team.s("mike"))
    assert reminder["decision"] == "warn"  # after the dedupe window, once more


def test_an_intent_declared_without_a_session_is_the_whole_members(svc, team):
    """From a terminal: the person's own agents aren't warned about it; teammates' edits still are told."""
    svc.intents.declare(team.m("aref"), title="Decimal totals", scope=["billing/**"])
    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/money.py")
    assert team.inbox("aref") == []
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/tax.py")
    assert [n["kind"] for n in team.inbox("aref")] == ["edit_impact"]
