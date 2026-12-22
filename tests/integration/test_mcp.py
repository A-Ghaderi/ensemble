"""MCP integration: Markdown rendering (pure), the Tools layer against a real HTTP server, the SDK
wiring in-process, and the real stdio protocol in a subprocess."""

from __future__ import annotations

import asyncio
import inspect
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Annotated, get_args, get_origin

import pytest

from ensemble.client import ApiError, Client, Config, Unreachable
from ensemble.client.api import place
from ensemble.integrations.mcp import render
from ensemble.integrations.mcp.render import Viewer
from ensemble.integrations.mcp.tools import NOT_CONFIGURED, Doc, Tools

ADMIN = "adm"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
NOW = 1_700_000_000.0
EXPECTED_TOOLS = {
    "team_status",
    "rate_warning",
    "declare_intent",
    "update_intent",
    "complete_intent",
    "check_conflicts",
    "claim",
    "release",
    "send_message",
    "inbox",
    "request_handoff",
    "record_decision",
    "list_decisions",
    "file_history",
}


# ======================================================================================== render (pure)

ME = Viewer(member_id="mem_me", session_id="ses_mine")


def test_viewer_names_own_rows_you():
    assert ME.who({"member_id": "mem_bob", "member_name": "bob"}) == "bob"
    assert ME.who({"member_id": "mem_bob", "member": "bob"}) == "bob"
    assert ME.who({"member_id": "mem_bob"}) == "?"
    assert ME.who({"member_id": "mem_me", "member_name": "me"}) == "you"
    assert ME.who({"member_id": "mem_me", "member_name": "me", "session_id": "ses_mine"}) == "you"
    assert ME.who({"member_id": "mem_me", "member_name": "me", "session_id": "ses_old"}) == "you (me, other session)"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (Unreachable("connection refused"), "ERROR: Ensemble server unreachable (connection refused)."),
        (ApiError(401, "bad token"), "ERROR: Ensemble rejected the credentials (bad token)."),
        (ApiError(403, "not yours"), "ERROR: not allowed — not yours."),
        (ApiError(404, "no such member"), "Not found: no such member."),
        (ApiError(409, "already claimed"), "Conflict: already claimed."),
        (ApiError(422, "title: required"), "ERROR: invalid arguments — title: required."),
        (ApiError(500, "boom"), "ERROR: Ensemble server returned 500: boom"),
    ],
)
def test_api_error_is_actionable_text(error, expected):
    assert render.api_error(error).startswith(expected)


@pytest.mark.parametrize(
    ("severity", "expected"),
    [("block", "holds an EXCLUSIVE claim"), ("high", "target the same code"), ("medium", "file/topic level")],
)
def test_overlap_advice_follows_the_most_severe_overlap(severity, expected):
    overlaps = [{"severity": "info", "member": "carol"}, {"severity": severity, "member": "bob"}]
    advice = render.overlap_advice(overlaps, "int_1")
    assert expected in advice
    assert "bob" in advice


def test_overlap_advice_without_overlaps_says_proceed():
    assert render.overlap_advice([], "int_1") == (
        'Advice: no overlaps — proceed. Call `complete_intent("int_1", summary)` when done.'
    )


def test_intent_declared_does_not_repeat_claim_overlaps():
    intent = {"id": "int_1", "title": "Refactor", "scope": ["src/a.py"]}
    overlaps = [{"severity": "medium", "message": "bob claims src/a.py", "claim_id": "clm_1", "member": "bob"}]
    conflicts = [
        {"severity": "medium", "message": "bob claims src/a.py", "claim_id": "clm_1"},
        {"severity": "low", "message": "carol claims src/**", "claim_id": "clm_2"},
    ]
    out = render.intent_declared(intent, overlaps, claim_note="Claimed (soft) ...", claim_conflicts=conflicts)
    assert out.splitlines()[:3] == ["Intent declared: `int_1` — «Refactor»", "Files: `src/a.py`", "Claimed (soft) ..."]
    assert "## Claim overlaps\n- [low] carol claims src/**" in out
    assert out.count("bob claims src/a.py") == 1
    assert "- [medium] bob claims src/a.py (`clm_1`)" in out


def test_check_results_orders_denials_first_and_counts():
    results = [
        {"path": "b.py", "decision": "allow", "conflicts": []},
        {"path": "a.py", "decision": "warn", "conflicts": [{"severity": "low", "message": "edited", "intent_id": "i"}]},
        {
            "path": "c.py",
            "decision": "deny",
            "conflicts": [{"severity": "block", "message": f"m{n}", "claim_id": "clm_x"} for n in range(8)],
        },
    ]
    out = render.check_results(results)
    assert out.startswith("## Conflict check — 3 file(s): 1 deny, 1 warn, 1 allow")
    assert out.index("**DENY** `c.py`") < out.index("**WARN** `a.py`")
    assert "- (block) m0 [`clm_x`]" in out
    assert "- …and 2 more." in out
    assert "m6" not in out
    assert "Clear: `b.py`" in out
    assert "request_handoff(path)" in out


def test_check_results_warn_only_advice():
    out = render.check_results([{"path": "a.py", "decision": "warn", "conflicts": []}])
    assert out.endswith("re-read those files before editing and keep others' changes.")


def test_inbox_rendering():
    assert render.inbox([], NOW) == "Inbox empty — no unread notifications."
    notes = [
        {
            "severity": "high",
            "kind": "handoff_request",
            "created_at": NOW - 120,
            "title": "bob needs src/a.py",
            "body": "please\n  release",
            "ref": {"path": "src/a.py"},
        }
    ]
    out = render.inbox(notes, NOW)
    assert "- [high] handoff_request · 2m ago — bob needs src/a.py (path: `src/a.py`)\n  please release" in out
    assert out.endswith("otherwise reply with `send_message`.")
    message = [{"severity": "info", "kind": "message", "created_at": NOW, "title": "hi"}]
    assert render.inbox(message, NOW).endswith("Reply with `send_message(to, body)` if needed.")


def test_decisions_rendering():
    assert render.decisions([], "", NOW) == "No team decisions."
    assert render.decisions([], "money", NOW) == "No team decisions matching 'money'."
    rows = [{"id": "dec_1", "title": "Use Decimal", "tags": ["billing"], "member_name": "alice", "created_at": NOW}]
    out = render.decisions(rows, " ", NOW)
    assert out == "## Team decisions (1)\n- `dec_1` «Use Decimal» [billing] — alice, just now"
    assert render.decision_recorded(rows[0]).startswith("Decision recorded: `dec_1` — «Use Decimal» [billing].")


def test_claims_taken_and_refused():
    claims = [{"id": "clm_1", "pattern": "src/**", "symbol": "Cart", "expires_at": NOW + 3600}]
    out = render.claims_taken(claims, [{"severity": "low", "message": "bob also claims"}], mode="soft", now=NOW)
    assert "- `src/**` :: `Cart` — id `clm_1`, expires in 1h00m" in out
    assert "Overlapping claims (holders were notified):\n- [low] bob also claims" in out
    assert "REFUSED — held by bob." in render.claim_refused("held by bob")
    assert render.nothing_released([]).endswith("You hold no manual/intent claims.")
    assert "`src/a.py` (`clm_1`)" in render.nothing_released([{"pattern": "src/a.py", "id": "clm_1"}])


def test_team_status_rendering():
    status = {
        "project": {"name": "shop", "settings": {"policy": "strict"}},
        "sessions": [
            {"id": "ses_mine", "member_id": "mem_me", "agent": "mcp", "status": "active", "last_seen": NOW},
            {"id": "ses_b", "member_id": "mem_b", "member_name": "bob", "branch": "main", "focus": "cart  totals"},
        ],
        "intents": [],
        "claims": [
            {"id": "clm_1", "pattern": "src/db/**", "mode": "exclusive", "member_id": "mem_b", "member_name": "bob"},
            {"id": "clm_2", "pattern": "src/a.py", "source": "auto", "member_id": "mem_me", "session_id": "ses_mine"},
        ],
        "hot_files": [{"path": "src/a.py", "edits": 3, "members": ["bob"], "last_at": NOW - 7200}],
        "decisions": [{"id": "dec_1", "title": "Use Decimal", "body": "never float"}],
    }
    out = render.team_status(status, ME, member_name="me", unread=2, now=NOW)
    assert out.startswith('# Team status — project "shop" (policy: strict)\nYou are **me**; your session: `ses_mine`.')
    assert "- **you (this session)** [mcp, active, just now]" in out
    assert "- **bob** [`main`, never] — «cart totals»" in out
    assert "## Intents (0)\n- None declared." in out
    assert "## Claims (1)\n- `src/db/**` — bob (EXCLUSIVE, expires no expiry; id `clm_1`)" in out
    assert "- Being edited right now: `src/a.py` (you)" in out
    assert "- `src/a.py` — 3 edits by bob (last 2h ago)" in out
    assert "- `dec_1` «Use Decimal» — «never float»" in out
    assert out.endswith("You have **2 unread notification(s)** — call `inbox`.")


def test_file_history_rendering():
    history = {
        "path": "src/cart.py",
        "claims": [],
        "intents": [{"id": "int_1", "status": "active", "title": "Cart", "member_id": "mem_me"}],
        "recent_edits": [],
        "dependents": ["src/checkout.py"],
    }
    out = render.file_history(history, ME, NOW)
    assert "### Claims (0)\n- None." in out
    assert "- `int_1` [active] you: «Cart»" in out
    assert "### Recent edits (0)\n- None recorded." in out
    assert out.endswith("### Imported by\n`src/checkout.py`")
    assert "### Imports" not in out


# ======================================================================================== tool interface (no server)


def _tool_methods() -> dict[str, inspect.Signature]:
    return {name: inspect.signature(getattr(Tools, name), eval_str=True) for name in EXPECTED_TOOLS}


def test_every_tool_parameter_is_documented():
    for name, signature in _tool_methods().items():
        for param in list(signature.parameters.values())[1:]:  # skip self
            assert get_origin(param.annotation) is Annotated, f"{name}({param.name}) lacks Annotated[..., Doc()]"
            assert any(isinstance(m, Doc) for m in get_args(param.annotation)[1:]), f"{name}({param.name})"


def test_tools_layer_does_not_import_the_sdk():
    code = (
        "import sys, ensemble.integrations.mcp.server, ensemble.integrations.mcp.tools;"
        "bad = sorted(m for m in sys.modules if m.split('.')[0] in ('mcp', 'pydantic'));"
        "assert not bad, bad"
    )
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT / "src")}
    subprocess.run([sys.executable, "-c", code], check=True, env=env, timeout=30)


def test_tool_specs_cover_every_tool():
    pytest.importorskip("mcp")
    from ensemble.integrations.mcp.server import TOOL_SPECS

    assert set(TOOL_SPECS) == EXPECTED_TOOLS


# ======================================================================================== Tools against a server


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def server_url(tmp_path_factory):
    uvicorn = pytest.importorskip("uvicorn")
    from ensemble.server.app import create_app

    db_path = str(tmp_path_factory.mktemp("mcpdb") / "ensemble.db")
    with pytest.MonkeyPatch.context() as mp:  # never let the semantic judge reach the network
        mp.setenv("ENSEMBLE_SEMANTIC", "off")
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        app = create_app(db_path=db_path, admin_token=ADMIN)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15
    while True:
        try:
            if Client(url, timeout=1).health()["ok"]:
                break
        except ApiError:
            pass
        if time.time() > deadline:
            raise RuntimeError("test server did not start")
        time.sleep(0.05)
    yield url
    srv.should_exit = True
    thread.join(timeout=5)


class Env:
    """A fresh project with two members (alice, bob), each with an MCP Tools instance in their own checkout."""

    def __init__(self, url: str, tmp: Path) -> None:
        self.url = url
        admin = Client(url)
        out = admin.create_project(ADMIN, f"shop-{time.time_ns()}", "guarded")
        self.pid = out["project"]["id"]
        self.tokens: dict[str, str] = {}
        self.roots: dict[str, str] = {}
        self.tools: dict[str, Tools] = {}
        for name in ("alice", "bob"):
            self.tokens[name] = admin.join(self.pid, out["join_code"], name)["token"]
            root = tmp / name / "repo"
            (root / "src").mkdir(parents=True)
            self.roots[name] = str(root)
            self.tools[name] = Tools(self.cfg(name), cwd=str(root), external_id=f"mcp-test-{name}", reload_config=False)

    def cfg(self, name: str) -> Config:
        return Config(server=self.url, project_id=self.pid, token=self.tokens[name], member=name, root=self.roots[name])

    def client(self, name: str) -> Client:
        return Client(self.url, self.pid, self.tokens[name])


@pytest.fixture
def env(server_url, tmp_path) -> Env:
    return Env(server_url, tmp_path)


def _intent_id(text: str) -> str:
    return text.split("`")[1]


def test_overlapping_intents_and_status(env):
    alice, bob = env.tools["alice"], env.tools["bob"]
    out = alice.declare_intent(
        "Switch invoice totals to Decimal", "money math", ["src/billing/invoice.py"], ["compute_tax"], "soft"
    )
    assert out.startswith("Intent declared: `int_")
    assert "None." in out
    assert "no overlaps" in out
    out_b = bob.declare_intent("Add VAT rounding", "", [env.roots["bob"] + "/src/billing/invoice.py"], ["compute_tax"])
    # absolute path under bob's repo root was normalized
    assert "`src/billing/invoice.py`" in out_b
    assert "Overlaps with others' work (" in out_b
    assert "(0)" not in out_b
    assert "alice" in out_b
    assert "Advice:" in out_b
    # alice is told about bob's overlapping intent
    inbox = alice.inbox()
    assert "intent_overlap" in inbox
    assert "bob" in inbox
    assert alice.inbox() == "Inbox empty — no unread notifications."

    status = bob.team_status()
    assert "# Team status" in status
    assert "You are **bob**" in status
    assert "Switch invoice totals to Decimal" in status
    assert "Add VAT rounding" in status
    assert "`src/billing/invoice.py`" in status


def test_exclusive_claim_denies_other_member_and_handoff(env):
    alice, bob = env.tools["alice"], env.tools["bob"]
    out = alice.claim(["src/db/migrations/**"], exclusive=True, reason="schema migration")
    assert "Claimed (exclusive)" in out
    assert "clm_" in out

    chk = bob.check_conflicts(["src/db/migrations/0003_add.sql", "src/other.py"])
    assert "1 deny" in chk
    assert "**DENY** `src/db/migrations/0003_add.sql`" in chk
    assert "alice" in chk
    assert "request_handoff" in chk
    assert "Clear: `src/other.py`" in chk
    # batch path (> 5 files) gives the same decision
    many = [f"src/db/migrations/{i}.sql" for i in range(6)]
    assert "6 deny" in bob.check_conflicts(many)

    refused = bob.claim(["src/db/migrations/0003_add.sql"], exclusive=True)
    assert "REFUSED" in refused

    assert "Nobody else holds a claim" in bob.request_handoff("src/unclaimed.py")
    hand = bob.request_handoff("src/db/migrations/0003_add.sql", "need to add a column")
    assert "Handoff requested from alice" in hand
    inbox = alice.inbox()
    assert "handoff_request" in inbox
    assert "need to add a column" in inbox
    assert "release" in inbox

    assert alice.release(["src/db/migrations/**"]) == "Released 1 claim(s)."
    assert "0 deny" in bob.check_conflicts(["src/db/migrations/0003_add.sql"])
    assert alice.release(["src/nothing/**"]).startswith("Released 0 claims")


def test_complete_intent_releases_claims(env):
    alice, bob = env.tools["alice"], env.tools["bob"]
    out = alice.declare_intent("Rewrite auth", files=["src/auth/"], claim="exclusive")
    iid = _intent_id(out)
    assert "Claimed (exclusive)" in out
    assert "1 deny" in bob.check_conflicts(["src/auth/login.py"])

    upd = alice.update_intent(iid, description="also sessions", symbols=["login"])
    assert f"Intent `{iid}` updated" in upd
    assert alice.update_intent(iid).startswith("Nothing to update")

    done = alice.complete_intent(iid, "Auth rewritten on argon2", "Callers must pass a Request now")
    assert "marked done" in done
    assert "Released 1 claim(s)" in done
    assert "0 deny" in bob.check_conflicts(["src/auth/login.py"])
    inbox = bob.inbox()
    assert "finished" in inbox
    assert "Callers must pass a Request now" in inbox
    intents = env.client("alice").list_intents()
    assert next(i for i in intents if i["id"] == iid)["status"] == "done"


def test_exclusive_intent_refused_keeps_intent(env):
    alice, bob = env.tools["alice"], env.tools["bob"]
    alice.claim(["src/core.py"], exclusive=True)
    out = bob.declare_intent("Touch core", files=["src/core.py"], claim="exclusive")
    assert out.startswith("Intent declared: `int_")
    assert "REFUSED" in out
    assert "EXCLUSIVE claim inside your scope" in out


def test_argument_validation(env):
    bob = env.tools["bob"]
    assert bob.declare_intent("x", claim="bogus") == "ERROR: claim must be one of none, soft, exclusive."
    assert bob.check_conflicts([]) == "ERROR: pass at least one file path."
    assert bob.claim(["  "]) == "ERROR: pass at least one file path or glob."
    assert bob.request_handoff("") == "ERROR: pass a file path."
    assert bob.file_history("./") == "ERROR: pass a file path."
    assert "nothing was claimed" in bob.declare_intent("No files")


def test_messages_decisions_and_file_history(env):
    alice, bob = env.tools["alice"], env.tools["bob"]
    assert "1 recipient" in alice.send_message("bob", "please don't touch the cart yet")
    assert "1 recipient" in alice.send_message("all", "deploy freeze at 5pm")
    inbox = bob.inbox()
    assert "please don't touch the cart yet" in inbox
    assert "deploy freeze" in inbox
    assert "Not found" in alice.send_message("nobody", "hi")

    rec = alice.record_decision("All money is Decimal", "never float", ["Billing"])
    assert rec.startswith("Decision recorded: `dec_")
    assert "[billing]" in rec
    listed = bob.list_decisions()
    assert "All money is Decimal" in listed
    assert "never float" in listed
    assert "alice" in listed
    assert "All money is Decimal" in bob.list_decisions("decimal")
    assert bob.list_decisions("nonexistent-xyz").startswith("No team decisions")
    assert "All money is Decimal" in bob.team_status()

    alice.claim(["src/cart.py"], reason="cart refactor")
    sid = alice.session_id()
    env.client("alice").record_edit(session_id=sid, path="src/cart.py", symbols=["Cart.total"], lines_added=3)
    env.client("bob").record_edit(session_id=bob.session_id(), path="src/checkout.py", imports=["src/cart.py"])
    hist = bob.file_history(env.roots["bob"] + "/src/cart.py")
    assert "## `src/cart.py`" in hist
    assert "cart refactor" in hist
    assert "`Cart.total`" in hist
    assert "+3/-0" in hist
    assert "Imported by" in hist
    assert "`src/checkout.py`" in hist


def test_session_resolution_prefers_hook_session(env):
    root = env.roots["alice"]
    # a Claude Code session registered by hooks for this checkout
    hook = env.client("alice").upsert_session(external_id="claude-123", agent="claude-code", cwd=root, branch="main")
    tools = Tools(env.cfg("alice"), cwd=root, external_id="mcp-x", reload_config=False)
    assert tools.session_id() == hook["id"]
    assert tools._session_source == "hook"
    # intents declared via MCP are attributed to the hook session
    iid = _intent_id(tools.declare_intent("Hooked work", files=["src/a.py"]))
    assert next(i for i in env.client("alice").list_intents() if i["id"] == iid)["session_id"] == hook["id"]


def test_session_resolution_falls_back_to_own_session(env):
    bob = env.tools["bob"]
    sid = bob.session_id()
    assert bob._session_source == "own"
    st = env.client("bob").status()
    own = next(s for s in st["sessions"] if s["id"] == sid)
    assert own["agent"] == "mcp"
    assert own["cwd"] == place(env.roots["bob"], env.pid)  # the folder, never its path
    assert env.roots["bob"] not in str(st)
    # cached, and re-upserting after the TTL resumes the same session
    assert bob.session_id() == sid
    bob._resolved_at -= 3600
    assert bob.session_id() == sid
    # once a hook session appears for the directory, the MCP process switches to it
    hook = env.client("bob").upsert_session(external_id="claude-9", agent="claude-code", cwd=env.roots["bob"])
    bob._resolved_at -= 3600
    assert bob.session_id() == hook["id"]
    # ended sessions are re-resolved
    env.client("bob").end_session(hook["id"])
    bob._resolved_at -= 3600
    assert bob.session_id() == sid


def test_unconfigured_and_unreachable(env, tmp_path, monkeypatch):
    for var in ("ENSEMBLE_SERVER", "ENSEMBLE_PROJECT", "ENSEMBLE_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ENSEMBLE_CREDENTIALS", str(tmp_path / "none.json"))
    t = Tools(Config(), cwd=str(tmp_path))
    assert t.team_status() == NOT_CONFIGURED
    assert "ensemble join" in t.claim(["a.py"])

    dead = Config(server=f"http://127.0.0.1:{_free_port()}", project_id=env.pid, token="x", root=str(tmp_path))
    client = Client(dead.server, dead.project_id, dead.token, timeout=2)
    out = Tools(dead, client=client, cwd=str(tmp_path)).team_status()
    assert out.startswith("ERROR: Ensemble server unreachable")

    bad = Config(server=env.url, project_id=env.pid, token="wrong", root=str(tmp_path))
    assert "re-run `ensemble join`" in Tools(bad, cwd=str(tmp_path), reload_config=False).inbox()


# ======================================================================================== MCP protocol


def test_registered_tools_in_process(env):
    mcp = pytest.importorskip("mcp")
    from ensemble.integrations.mcp.server import build_server

    server = build_server(env.tools["alice"])

    async def run():
        async with mcp.Client(server) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            res = await c.call_tool("declare_intent", {"title": "Via MCP", "files": ["src/x.py"]})
            return tools, res

    tools, res = asyncio.run(run())
    assert set(tools) == EXPECTED_TOOLS
    assert all(t.description for t in tools.values())
    declare = tools["declare_intent"].input_schema
    assert declare["required"] == ["title"]
    assert declare["properties"]["files"]["default"] == []
    assert declare["properties"]["claim"]["enum"] == ["none", "soft", "exclusive"]
    # every parameter carries its Doc() description into the schema
    for tool in tools.values():
        for prop in tool.input_schema["properties"].values():
            assert prop.get("description"), tool.name
    assert tools["team_status"].annotations.read_only_hint
    assert not res.is_error
    assert res.content[0].text.startswith("Intent declared")


def test_stdio_protocol(env, tmp_path):
    mcp = pytest.importorskip("mcp")

    env.tools["bob"].declare_intent("Visible over stdio", files=["src/stdio.py"])
    params = mcp.StdioServerParameters(
        command=sys.executable,
        args=["-m", "ensemble.integrations.mcp.server"],
        cwd=str(tmp_path),
        env={
            "ENSEMBLE_SERVER": env.url,
            "ENSEMBLE_PROJECT": env.pid,
            "ENSEMBLE_TOKEN": env.tokens["alice"],
            "ENSEMBLE_CREDENTIALS": str(tmp_path / "creds.json"),
            "PYTHONPATH": str(PROJECT_ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""),
        },
    )

    async def run():
        async with mcp.Client(params, read_timeout_seconds=30) as c:
            names = [t.name for t in (await c.list_tools()).tools]
            res = await c.call_tool("team_status", {})
            return names, res, c.instructions

    names, res, instructions = asyncio.run(asyncio.wait_for(run(), 60))
    assert set(names) == EXPECTED_TOOLS
    assert len(names) == len(EXPECTED_TOOLS)
    assert instructions
    assert "declare_intent" in instructions
    text = res.content[0].text
    assert not res.is_error
    assert "# Team status" in text
    assert "You are **alice**" in text
    assert "Visible over stdio" in text
