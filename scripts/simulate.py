#!/usr/bin/env python3
"""End-to-end multi-agent simulation & demo seeder for Ensemble.

Three contributors (aref, sara, mike) each run a scripted "agent" in its own thread and talk to
an Ensemble server exactly the way the Claude Code hooks / MCP tools do (``ensemble.client.Client``):
session upsert, heartbeats with focus, declare_intent, a check before every edit, record_edit with
symbols + imports, inbox polling, messages, handoffs and a team decision.

The story (≈20 s, randomized jitter, causal order enforced with events):

  1. aref migrates money to Decimal — exclusive claim on billing/money.py, records the decision.
  2. sara adds VAT in billing/invoice.py — warned that aref touched the file, edits compute_tax;
     aref then hits a same-symbol overlap on compute_tax and leaves it to her.
  3. mike builds the checkout page, which imports billing/api.py — aref's API change notifies him
     (dependency impact).
  4. mike needs billing/money.py → denied by aref's exclusive claim → request_handoff →
     aref completes the intent (claims released) → mike proceeds.

Usage:
  python scripts/simulate.py                       # in-process server, temp DB, exits with a summary
  python scripts/simulate.py --keep-running        # …then keep serving the dashboard until Ctrl-C
  python scripts/simulate.py --server http://host:8787 --admin-token T
"""

from __future__ import annotations

import argparse
import os
import random
import socket
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))

from ensemble.client import ApiError, Client  # noqa: E402

# ------------------------------------------------------------------ output

USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


AGENT_COLOR = {"aref": "1;35", "sara": "1;36", "mike": "1;33", "server": "1;37"}
DECISION_COLOR = {"allow": "32", "warn": "33", "deny": "1;31"}
_print_lock = threading.Lock()
T_START = time.time()


def say(agent: str, text: str) -> None:
    with _print_lock:
        stamp = _c("2", f"{time.time() - T_START:6.2f}s")
        print(f"{stamp} {_c(AGENT_COLOR.get(agent, '1'), f'{agent:>5}')} │ {text}", flush=True)


# ------------------------------------------------------------------ bookkeeping


@dataclass
class Stats:
    lock: threading.Lock = field(default_factory=threading.Lock)
    decisions: Counter = field(default_factory=Counter)
    notifications: Counter = field(default_factory=Counter)  # kind -> count
    received: dict = field(default_factory=lambda: {"aref": [], "sara": [], "mike": []})
    checks: list = field(default_factory=list)  # (agent, path, result)
    facts: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)


STATS = Stats()


class Story:
    """Causal checkpoints so the narrative holds regardless of jitter."""

    def __init__(self) -> None:
        self.aref_claimed = threading.Event()
        self.sara_edited = threading.Event()
        self.mike_on_checkout = threading.Event()
        self.aref_api_changed = threading.Event()
        self.handoff_requested = threading.Event()
        self.released = threading.Event()
        self.mike_done = threading.Event()
        self.sara_done = threading.Event()


class Agent:
    def __init__(self, name: str, server: str, pid: str, token: str, story: Story, speed: float, rng: random.Random):
        self.name, self.story, self.speed, self.rng = name, story, speed, rng
        self.api = Client(server, pid, token, timeout=10)
        self.sid = ""

    # ---- pacing
    def pause(self, lo: float = 0.4, hi: float = 1.2) -> None:
        time.sleep(self.rng.uniform(lo, hi) * self.speed)

    def wait(self, ev: threading.Event, what: str) -> None:
        if not ev.wait(60):
            raise RuntimeError(f"{self.name} timed out waiting for {what}")

    # ---- hook-equivalent operations
    def start(self, branch: str, focus: str) -> None:
        s = self.api.upsert_session(
            external_id=f"claude-{self.name}-{int(T_START)}",
            agent="claude-code",
            cwd=f"/home/{self.name}/acme-shop",
            branch=branch,
            focus=focus,
        )
        self.sid = s["id"]
        say(self.name, f"SessionStart  session={self.sid} branch={branch}")
        brief = self.api.briefing(self.sid)
        who = [ln for ln in brief.splitlines() if ln.startswith("- **")]
        say(self.name, _c("2", f"briefing: {len(brief)} chars, {len(who)} active teammates/decisions listed"))
        with STATS.lock:
            STATS.facts.setdefault("briefings", {})[self.name] = brief

    def prompt(self, focus: str) -> None:
        self.api.heartbeat(self.sid, focus=focus)
        say(self.name, f'UserPromptSubmit  focus="{focus}"')
        self.poll()

    def check(self, path: str, symbols: list[str]) -> dict:
        r = self.api.check(path, symbols, self.sid)
        d = r["decision"]
        with STATS.lock:
            STATS.decisions[d] += 1
            STATS.checks.append((self.name, path, r))
        sym = f" {symbols}" if symbols else ""
        say(self.name, f"PreToolUse Edit {path}{sym} → {_c(DECISION_COLOR[d], d.upper())}")
        if d != "allow":
            for line in r["context"].splitlines()[1:]:
                if line.startswith("- "):
                    say(self.name, _c(DECISION_COLOR[d], f"    {line}"))
        return r

    def edit(
        self, path: str, symbols: list[str], imports: list[str] | None = None, added: int = 5, removed: int = 2
    ) -> dict | None:
        r = self.check(path, symbols)
        if r["decision"] == "deny":
            return r
        self.pause(0.2, 0.5)
        out = self.api.record_edit(
            session_id=self.sid,
            path=path,
            symbols=symbols,
            tool="Edit",
            lines_added=added,
            lines_removed=removed,
            imports=imports,
        )
        note = f", notified {out['notifications_created']}" if out.get("notifications_created") else ""
        say(self.name, _c("2", f"PostToolUse recorded edit {path} (+{added}/-{removed}){note}"))
        self.poll()
        return r

    def poll(self) -> list[dict]:
        notes = self.api.notifications(self.sid, mark_delivered=True)
        for n in notes:
            with STATS.lock:
                STATS.notifications[n["kind"]] += 1
                STATS.received[self.name].append(n)
            sev = n["severity"]
            col = {"high": "1;31", "medium": "33", "low": "36"}.get(sev, "34")
            say(self.name, _c(col, f"  ✉ [{n['kind']}/{sev}] {n['title']}"))
        return notes

    def wait_for(self, kind: str, timeout: float = 30) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for n in self.poll():
                if n["kind"] == kind:
                    return n
            with STATS.lock:
                for n in STATS.received[self.name]:
                    if n["kind"] == kind:
                        return n
            time.sleep(0.3 * self.speed + 0.05)
        raise RuntimeError(f"{self.name} never received a {kind} notification")

    def end(self) -> None:
        self.api.end_session(self.sid)
        say(self.name, "SessionEnd")


# ------------------------------------------------------------------ scripts


def aref_script(a: Agent, keep: bool) -> None:
    s = a.story
    a.start("aref/decimal-money", "Migrate all money handling to Decimal")
    a.prompt("Migrate billing money handling from float to Decimal")
    r = a.api.declare_intent(
        session_id=a.sid,
        title="Migrate money to Decimal",
        description="Replace float amounts with Decimal in Money and its callers.",
        scope=["billing/money.py"],
        symbols=["Money"],
        claim_mode="exclusive",
    )
    a.intent_id = r["intent"]["id"]  # type: ignore[attr-defined]
    say(
        a.name,
        f'declare_intent "Migrate money to Decimal" → exclusive claim on billing/money.py '
        f"({len(r['claims'])} claim, {len(r['overlaps'])} overlaps)",
    )
    d = a.api.record_decision(
        "All money is Decimal",
        "Never use float for amounts; use billing.money.Money (Decimal inside).",
        ["billing", "money"],
    )
    say(a.name, f'record_decision "{d["title"]}"')
    a.pause()
    a.edit("billing/money.py", ["Money", "Money.add"], imports=[], added=40, removed=22)
    a.pause()
    a.edit("billing/invoice.py", ["Invoice.total"], imports=["billing/money.py"], added=6, removed=4)
    s.aref_claimed.set()

    a.wait(s.sara_edited, "sara's VAT edit")
    a.pause()
    a.prompt("Update compute_tax to return Decimal")
    r = a.check("billing/invoice.py", ["compute_tax"])
    with STATS.lock:
        STATS.facts["aref_same_symbol"] = any(
            c["kind"] == "edit" and c["severity"] == "high" and c["member"] == "sara" for c in r["conflicts"]
        )
    say(a.name, "agent decides to leave compute_tax to sara and tells her")
    a.api.send_message("sara", "I left compute_tax to you: please return Money (Decimal), not float.", a.sid)

    a.wait(s.mike_on_checkout, "mike's checkout work")
    a.pause()
    a.prompt("Make the billing API return Decimal amounts")
    r = a.edit("billing/api.py", ["charge"], imports=["billing/money.py"], added=8, removed=8)
    with STATS.lock:
        STATS.facts["aref_saw_dependency"] = any(c["kind"] == "dependency" for c in r["conflicts"])
    s.aref_api_changed.set()

    # wait until mike is blocked and asks for the file
    n = a.wait_for("handoff_request")
    with STATS.lock:
        STATS.facts["aref_handoff"] = n
    a.pause(0.3, 0.8)
    say(a.name, "agent finishes the migration and completes the intent (releases the claim)")
    a.api.update_intent(
        a.intent_id,
        status="done",  # type: ignore[attr-defined]
        handoff_note="money.py is Decimal-only now; Money.format() is free for the UI.",
    )
    s.released.set()
    a.wait(s.mike_done, "mike to finish")
    a.wait(s.sara_done, "sara to finish")
    a.pause(0.3, 0.6)
    a.poll()
    if not keep:
        a.end()


def sara_script(a: Agent, keep: bool) -> None:
    s = a.story
    a.wait(s.aref_claimed, "aref's claim")
    a.start("sara/vat", "Add VAT to invoices")
    with STATS.lock:
        STATS.facts["sara_briefing_has_decision"] = "All money is Decimal" in STATS.facts["briefings"]["sara"]
    a.prompt("Add VAT (20%) to invoice totals")
    r = a.api.declare_intent(
        session_id=a.sid,
        title="Add VAT to invoices",
        description="compute_tax applies VAT per line; totals include tax.",
        scope=["billing/invoice.py", "billing/tax.py"],
        symbols=["compute_tax"],
        claim_mode="soft",
    )
    say(
        a.name,
        f'declare_intent "Add VAT to invoices" (soft) → {len(r["overlaps"])} overlap(s): '
        + "; ".join(o["message"] for o in r["overlaps"][:2]),
    )
    a.pause()
    r = a.edit(
        "billing/invoice.py", ["compute_tax"], imports=["billing/money.py", "billing/tax.py"], added=12, removed=3
    )
    with STATS.lock:
        STATS.facts["sara_warned"] = r["decision"] == "warn"
    a.pause()
    a.edit("billing/tax.py", ["VAT_RATE"], added=3, removed=0)
    s.sara_edited.set()
    msg = a.wait_for("message")
    with STATS.lock:
        STATS.facts["sara_message"] = msg
    a.pause()
    a.prompt("Return Money from compute_tax as aref asked")
    a.edit("billing/invoice.py", ["compute_tax"], added=2, removed=2)
    a.api.send_message("aref", "Done: compute_tax returns Money now.", a.sid)
    s.sara_done.set()
    if not keep:
        a.pause()
        a.end()


def mike_script(a: Agent, keep: bool) -> None:
    s = a.story
    a.wait(s.aref_claimed, "aref's claim")
    a.pause(0.5, 1.5)
    a.start("mike/checkout", "Checkout page shows invoice totals")
    a.prompt("Build the checkout summary component")
    r = a.api.declare_intent(
        session_id=a.sid,
        title="Checkout page totals",
        description="Checkout page renders totals from the billing API.",
        scope=["web/checkout/**"],
        claim_mode="soft",
    )
    say(a.name, f'declare_intent "Checkout page totals" (soft) → {len(r["overlaps"])} overlap(s)')
    a.pause()
    a.edit(
        "web/checkout/page.tsx",
        ["CheckoutPage"],
        imports=["billing/api.py", "web/checkout/summary.tsx"],
        added=30,
        removed=0,
    )
    a.edit("web/checkout/summary.tsx", ["Summary"], added=18, removed=0)
    s.mike_on_checkout.set()

    a.wait(s.aref_api_changed, "aref's API change")
    n = a.wait_for("edit_impact")
    with STATS.lock:
        STATS.facts["mike_dependency_note"] = n
    a.pause()
    a.prompt("Format amounts with Money.format in the summary")
    r = a.check("billing/money.py", ["Money.format"])
    with STATS.lock:
        STATS.facts["mike_denied"] = r["decision"] == "deny"
    if r["decision"] == "deny":
        say(a.name, "agent does not work around the block → request_handoff")
        h = a.api.request_handoff("billing/money.py", "Need to add Money.format() for the checkout UI.", a.sid)
        say(a.name, f"request_handoff → notified {', '.join(h['notified'])}")
        s.handoff_requested.set()
        a.wait(s.released, "aref to release")
        a.wait_for("handoff")
        a.pause(0.2, 0.6)
    r = a.edit("billing/money.py", ["Money.format"], added=7, removed=0)
    with STATS.lock:
        STATS.facts["mike_after_release"] = r["decision"]
    a.edit("web/checkout/summary.tsx", ["Summary"], added=2, removed=1)
    s.mike_done.set()
    if not keep:
        a.pause()
        a.end()


# ------------------------------------------------------------------ server


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def start_inprocess_server(port: int, strict_port: bool) -> tuple[str, str, Callable[[], None]]:
    """``(url, admin token, stop)``."""
    import uvicorn  # noqa: PLC0415 (only needed when serving in-process)

    from ensemble.server.app import create_app  # noqa: PLC0415

    if not _port_free(port):
        if strict_port:
            raise SystemExit(f"port {port} is busy; pass --port")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
    tmp = tempfile.mkdtemp(prefix="ensemble-sim-")
    admin = "adm_sim_" + os.urandom(6).hex()
    app = create_app(db_path=os.path.join(tmp, "ensemble.db"), admin_token=admin)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        raise SystemExit("in-process server failed to start")
    say("server", f"in-process Ensemble at http://127.0.0.1:{port} (db {tmp}/ensemble.db)")

    def stop() -> None:
        # wait for it: Python crashed now and then (exit 139) when it exited with this thread still running
        server.should_exit = True
        th.join(15)

    return f"http://127.0.0.1:{port}", admin, stop


# ------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", help="use an existing server instead of starting one in-process")
    ap.add_argument("--admin-token", help="admin token of --server")
    ap.add_argument(
        "--keep-running", action="store_true", help="keep the server/sessions up and print the dashboard URL"
    )
    ap.add_argument("--port", type=int, default=8787, help="port for the in-process server (default 8787)")
    ap.add_argument("--speed", type=float, default=2.0, help="pause multiplier (default 2.0 ≈ 20 s story; 0.2 = fast)")
    ap.add_argument("--seed", type=int, default=None, help="random seed for the jitter")
    ap.add_argument("--semantic", action="store_true", help="allow the Claude semantic judge (default: lexical)")
    args = ap.parse_args(argv)
    if not args.semantic:
        os.environ.setdefault("ENSEMBLE_SEMANTIC", "off")

    stop_server = None
    if args.server:
        if not args.admin_token:
            ap.error("--admin-token is required with --server")
        base, admin = args.server.rstrip("/"), args.admin_token
    else:
        base, admin, stop_server = start_inprocess_server(args.port, strict_port=args.keep_running)

    root = Client(base)
    try:
        root.health()
    except ApiError as e:
        print(f"cannot reach {base}: {e}", file=sys.stderr)
        return 2
    try:
        proj = root.create_project(admin, "acme-shop", "guarded", admin_name="aref")
    except ApiError as e:
        print(f"cannot create project on {base}: {e}", file=sys.stderr)
        return 2
    pid = proj["project"]["id"]
    tokens = {"aref": proj["admin_token"]}
    for name in ("sara", "mike"):
        tokens[name] = root.join(pid, proj["join_code"], name)["token"]
    say("server", f"project acme-shop {pid}; members aref (admin), sara, mike")

    story = Story()
    seed = args.seed if args.seed is not None else random.randrange(1 << 30)
    agents = {
        n: Agent(n, base, pid, tokens[n], story, args.speed, random.Random(seed + i))
        for i, n in enumerate(("aref", "sara", "mike"))
    }
    scripts = {"aref": aref_script, "sara": sara_script, "mike": mike_script}

    def runner(name: str) -> None:
        try:
            scripts[name](agents[name], args.keep_running)
        except Exception as e:
            with STATS.lock:
                STATS.errors.append(f"{name}: {type(e).__name__}: {e}")
            say(name, _c("1;31", f"ERROR {type(e).__name__}: {e}"))
            # unblock everyone so the run terminates
            for ev in vars(story).values():
                ev.set()

    threads = [threading.Thread(target=runner, args=(n,), name=n) for n in scripts]
    t0 = time.time()
    [t.start() for t in threads]
    [t.join(120) for t in threads]
    elapsed = time.time() - t0

    # ---------------------------------------------------------- summary & assertions
    f = STATS.facts
    st = Client(base, pid, tokens["aref"]).status()
    print()
    print(_c("1", "══ Summary ══════════════════════════════════════════════════════"))
    print(f"  story duration          {elapsed:.1f}s (seed {seed})")
    print(
        f"  edit checks             {sum(STATS.decisions.values())}  "
        f"(allow {STATS.decisions['allow']}, warn {STATS.decisions['warn']}, deny {STATS.decisions['deny']})"
    )
    print(f"  conflicts prevented     {_c('1;31', str(STATS.decisions['deny']))} (edits denied by an exclusive claim)")
    print(f"  warnings delivered      {_c('33', str(STATS.decisions['warn']))} (context injected before an edit)")
    total_notes = sum(STATS.notifications.values())
    print(
        f"  notifications delivered {_c('36', str(total_notes))}  "
        + ", ".join(f"{k}={v}" for k, v in sorted(STATS.notifications.items()))
    )
    print(
        f"  active claims now       {len(st['claims'])}; intents {len(st['intents'])}; decisions {len(st['decisions'])}"
    )

    expectations = [
        ("sara's briefing carries the team decision", f.get("sara_briefing_has_decision")),
        ("sara was warned before editing invoice.py", f.get("sara_warned")),
        ("aref saw sara's same-symbol edit (compute_tax)", f.get("aref_same_symbol")),
        ("sara received aref's message", bool(f.get("sara_message"))),
        ("aref's check on billing/api.py flagged mike's dependent work", f.get("aref_saw_dependency")),
        (
            "mike was notified of the dependency impact",
            bool(f.get("mike_dependency_note")) and "imports" in (f.get("mike_dependency_note") or {}).get("body", ""),
        ),
        ("mike was denied on billing/money.py", f.get("mike_denied")),
        ("aref received mike's handoff request", bool(f.get("aref_handoff"))),
        ("aref was told mike was blocked", STATS.notifications["blocked_attempt"] >= 1),
        ("mike proceeded after release (not denied)", f.get("mike_after_release") in ("allow", "warn")),
        (
            "at least 1 deny, 3 warnings, 6 notifications",
            STATS.decisions["deny"] >= 1 and STATS.decisions["warn"] >= 3 and total_notes >= 6,
        ),
        ("no agent errors", not STATS.errors),
    ]
    ok = True
    for label, passed in expectations:
        ok &= bool(passed)
        print(f"  {_c('32', '✓') if passed else _c('1;31', '✗')} {label}")
    for e in STATS.errors:
        print(_c("1;31", f"  error: {e}"))

    if args.keep_running:
        url = base.replace("localhost", "127.0.0.1")
        print()
        print(_c("1", f"Dashboard: {url}/#project={pid}&token={tokens['aref']}"))
        print(f"  sara: {url}/#project={pid}&token={tokens['sara']}")
        print(f"  mike: {url}/#project={pid}&token={tokens['mike']}")
        print(f"  admin token: {admin}")
        print("Press Ctrl-C to stop.")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    if stop_server is not None:
        stop_server()
    print(_c("1;32", "SIMULATION OK") if ok else _c("1;31", "SIMULATION FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
