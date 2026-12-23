"""Intents inferred from an agent's prompt and edits when it declared none."""

from __future__ import annotations

from ensemble.server.services import Ensemble
from support.team import Team


def _model_judge(calls: list[tuple[str, list[str]]], reason: str = "Both write a duration formatter."):
    def judge(intent, others):
        calls.append((intent["title"], [o["title"] for o in others]))
        return [{"intent_id": o["id"], "severity": "high", "reason": reason, "source": "claude"} for o in others]

    judge.slow = True
    return judge


def _inferred(svc: Ensemble, pid: str, name: str) -> list[dict]:
    return [i for i in svc.intents.by_status(pid, "active") if i["implicit"] and i["member_name"] == name]


def test_an_undeclared_edit_gets_an_intent_from_the_prompt_and_widens_with_later_edits(team, clock):
    svc = team.svc
    svc.sessions.heartbeat(team.m("sara"), team.s("sara"), focus="Show a human-readable ETA on the progress bar")
    svc.activity.record_edit(
        team.m("sara"), team.s("sara"), "src/termui.py", ["ProgressBar.eta"], signatures=["def eta(self) -> str"]
    )
    (intent,) = _inferred(svc, team.pid, "sara")
    assert intent["title"] == "Show a human-readable ETA on the progress bar"
    assert (intent["scope"], intent["symbols"], intent["signatures"]) == (
        ["src/termui.py"],
        ["ProgressBar.eta"],
        ["def eta(self) -> str"],
    )
    svc.activity.record_edit(
        team.m("sara"), team.s("sara"), "src/fmt.py", [], signatures=["def format_duration(seconds: float) -> str"]
    )
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "src/termui.py", ["ProgressBar.eta"])
    (intent,) = _inferred(svc, team.pid, "sara")
    assert intent["scope"] == ["src/termui.py", "src/fmt.py"]
    assert intent["signatures"] == ["def eta(self) -> str", "def format_duration(seconds: float) -> str"]
    assert "inferred" in svc.views.briefing(team.m("mike"), team.s("mike"))


def test_without_a_prompt_the_title_names_the_file_until_one_arrives(team):
    svc = team.svc
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "src/fmt.py")
    assert _inferred(svc, team.pid, "sara")[0]["title"] == "Editing fmt.py"
    svc.sessions.heartbeat(team.m("sara"), team.s("sara"), focus="Add a size formatter")
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "src/fmt.py")
    (intent,) = _inferred(svc, team.pid, "sara")
    assert (intent["title"], intent["description"]) == ("Add a size formatter", "Add a size formatter")


def test_inferred_intents_stay_out_of_file_checks_and_lexical_judging(team):
    """The edit itself is the file-level signal; a prompt's words are too weak for the lexical judge."""
    svc = team.svc
    svc.sessions.heartbeat(team.m("sara"), team.s("sara"), focus="format durations for the ETA")
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "src/termui.py", ["eta"])
    r = svc.activity.check(team.m("mike"), "src/termui.py", ["eta"], team.s("mike"))
    assert [c["kind"] for c in r["conflicts"]] == ["edit"]
    d = svc.intents.declare(
        team.m("mike"), title="format durations helper", scope=["src/termui.py"], session_id=team.s("mike")
    )
    assert [o["kind"] for o in d["overlaps"]] == ["claim"]  # sara's edit lease, not her inferred intent
    assert not any("duplicate" in n["title"] for n in team.inbox("sara"))


def test_editors_outside_agents_infer_nothing(team):
    team.svc.activity.record_edit(team.m("sara"), team.s("sara"), "a.py", tool="editor")
    assert _inferred(team.svc, team.pid, "sara") == []


def test_a_model_judge_compares_undeclared_work_and_tells_both_agents(db, clock):
    calls: list[tuple[str, list[str]]] = []
    queued: list = []
    svc = Ensemble(db, judge=_model_judge(calls), clock=clock, background=queued.append)
    t = Team(svc)
    svc.sessions.heartbeat(t.m("sara"), t.s("sara"), focus="Human-readable ETA")
    svc.activity.record_edit(t.m("sara"), t.s("sara"), "src/termui.py", signatures=["def _fmt(s: float) -> str"])
    queued.pop()()  # nobody else yet: the judge is not even asked
    svc.sessions.heartbeat(t.m("mike"), t.s("mike"), focus="Elapsed time in the summary line")
    svc.activity.record_edit(t.m("mike"), t.s("mike"), "src/summary.py", signatures=["def human_time(s) -> str"])
    queued.pop()()
    assert calls == [("Elapsed time in the summary line", ["Human-readable ETA"])]
    (theirs,) = t.inbox("sara")
    assert "mike started «Elapsed time in the summary line»" in theirs["title"]
    (mine,) = t.inbox("mike")
    assert "Both write a duration formatter." in mine["body"]


def test_drift_is_judged_again_soon_but_not_on_every_edit(db, clock):
    calls: list[tuple[str, list[str]]] = []
    queued: list = []
    scheduled: list = []
    svc = Ensemble(
        db,
        judge=_model_judge(calls),
        clock=clock,
        background=queued.append,
        later=lambda delay, task: scheduled.append((delay, task)),
    )
    t = Team(svc)
    svc.intents.declare(t.m("mike"), title="Duration helper", scope=["src/fmt.py"], session_id=t.s("mike"))
    svc.sessions.heartbeat(t.m("sara"), t.s("sara"), focus="Human-readable ETA")

    def drain() -> None:
        while queued:
            queued.pop(0)()

    def edit(signature: str) -> None:
        svc.activity.record_edit(t.m("sara"), t.s("sara"), "src/termui.py", signatures=[signature])
        drain()

    drain()
    calls.clear()
    edit("def eta(self)")
    assert [c[0] for c in calls] == ["Human-readable ETA"]
    clock.advance(10)
    edit("def _fmt_seconds(s)")  # drifted, but judged a moment ago: scheduled for when allowed
    edit("def _fmt_seconds(s)")
    assert len(calls) == 1
    ((delay, task),) = scheduled
    assert delay == 20
    clock.advance(delay)
    task()
    drain()
    assert len(calls) == 2  # judged again without waiting for another edit
    clock.advance(300)
    edit("def eta(self)")  # nothing new
    assert len(calls) == 2


def test_a_long_prompt_gives_way_to_the_code_in_the_title(team):
    svc = team.svc
    svc.sessions.heartbeat(team.m("sara"), team.s("sara"), focus="You are sara. " + "Context. " * 40 + "Add ETA.")
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "src/click/termui.py", ["ProgressBar.eta"])
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "src/click/_fmt.py", ["format_duration"])
    (intent,) = _inferred(svc, team.pid, "sara")
    assert intent["title"] == "Editing termui.py, _fmt.py (ProgressBar.eta, format_duration)"
    assert intent["description"].endswith("Add ETA.")  # the whole prompt, for the judge


def test_the_title_skips_a_role_play_opener():
    from ensemble.server.services.intents import task_title

    assert task_title("Add a size formatter. Use it in Path.") == "Add a size formatter."
    assert task_title("You are alice, a developer. Fix the ETA display") == "Fix the ETA display"
    assert task_title("Your issue:\n\nAdd `max_size` to click.Path") == "Add `max_size` to click.Path"
    assert task_title("Issue:") == "Issue"
    assert len(task_title("x" * 500)) == 160


def test_declaring_replaces_the_inferred_intent_and_keeps_what_was_written(db, clock):
    calls: list[tuple[str, list[str]]] = []
    queued: list = []
    svc = Ensemble(db, judge=_model_judge(calls), clock=clock, background=queued.append)
    t = Team(svc)
    svc.activity.record_edit(t.m("sara"), t.s("sara"), "src/fmt.py", signatures=["def format_size(n: int) -> str"])
    r = svc.intents.declare(t.m("sara"), title="Size formatter", scope=["src/fmt.py"], session_id=t.s("sara"))
    assert _inferred(svc, t.pid, "sara") == []
    assert r["intent"]["signatures"] == ["def format_size(n: int) -> str"]
    svc.activity.record_edit(t.m("sara"), t.s("sara"), "src/fmt.py", signatures=["def parse_size(s: str) -> int"])
    (declared,) = svc.intents.by_status(t.pid, "active")
    assert declared["signatures"] == ["def format_size(n: int) -> str", "def parse_size(s: str) -> int"]
    assert not declared["implicit"]


def _focus(svc: Ensemble, t: Team, name: str, focus: str) -> None:
    """What the API does with a prompt: the session's focus, then its inferred intent."""
    session = svc.sessions.heartbeat(t.m(name), t.s(name), focus=focus)
    svc.intents.track_focus(t.m(name), session)


def test_a_prompt_is_judged_against_teammates_work_before_any_edit(db, clock):
    """The same bug reported twice in other words: with a model judge, the second agent hears of the
    first one's work as its prompt arrives, not at its first edit (by then it is writing the fix)."""
    calls: list[tuple[str, list[str]]] = []
    queued: list = []
    svc = Ensemble(
        db, judge=_model_judge(calls, "Both are the tax rounding bug."), clock=clock, background=queued.append
    )
    t = Team(svc)
    svc.sessions.heartbeat(t.m("mike"), t.s("mike"), focus="Receipts are a cent short")
    svc.activity.record_edit(t.m("mike"), t.s("mike"), "shop/pricing.py", ["price_with_tax"])
    while queued:
        queued.pop(0)()
    calls.clear()
    _focus(svc, t, "sara", "EU cart totals don't match accounting")
    while queued:
        queued.pop(0)()
    assert calls == [("EU cart totals don't match accounting", ["Receipts are a cent short"])]
    (intent,) = _inferred(svc, t.pid, "sara")
    assert intent["scope"] == []
    (mine,) = t.inbox("sara")
    assert "Both are the tax rounding bug." in mine["body"]
    assert any("sara started" in n["title"] for n in t.inbox("mike"))
    # the first edit widens the same intent; it doesn't start another
    svc.activity.record_edit(t.m("sara"), t.s("sara"), "shop/cart.py", ["Cart.total"])
    (intent,) = _inferred(svc, t.pid, "sara")
    assert (intent["title"], intent["scope"]) == ("EU cart totals don't match accounting", ["shop/cart.py"])


def test_a_prompt_alone_starts_nothing_without_a_model_judge(team):
    _focus(team.svc, team, "sara", "Fix the receipts")
    assert _inferred(team.svc, team.pid, "sara") == []


def test_a_new_prompt_updates_the_inferred_intent_and_a_declared_one_wins(db, clock):
    calls: list[tuple[str, list[str]]] = []
    svc = Ensemble(db, judge=_model_judge(calls), clock=clock, background=lambda task: None)
    t = Team(svc)
    _focus(svc, t, "sara", "Fix the receipts")
    _focus(svc, t, "sara", "Fix the receipts")
    _focus(svc, t, "sara", "Now the invoices")
    (intent,) = _inferred(svc, t.pid, "sara")
    assert (intent["title"], intent["description"]) == ("Now the invoices", "Now the invoices")
    svc.intents.declare(t.m("sara"), title="Invoices", scope=["shop/invoice.py"], session_id=t.s("sara"))
    _focus(svc, t, "sara", "And the receipts again")
    assert _inferred(svc, t.pid, "sara") == []


def test_a_restarted_agent_is_not_told_it_duplicates_its_own_earlier_session(db, clock):
    """Seen in the benchmark: an agent resuming its task in the same checkout was told, at high
    severity, that its own earlier session's identical work might be a duplicate."""
    calls: list[tuple[str, list[str]]] = []
    queued: list = []
    svc = Ensemble(db, judge=_model_judge(calls), clock=clock, background=queued.append)
    t = Team(svc)
    _focus(svc, t, "sara", "Invoices in euros")
    again = svc.sessions.upsert(t.m("sara"), external_id="sara-2", agent="claude-code", cwd="/home/sara/shop")
    session = svc.sessions.heartbeat(t.m("sara"), again["id"], focus="Invoices in euros, carry on")
    svc.intents.track_focus(t.m("sara"), session)
    while queued:
        queued.pop(0)()
    assert all(others == [] for _, others in calls)  # the judge isn't even asked about her own work
    assert t.inbox("sara", session=False) == []


def test_one_overlap_between_two_people_is_told_once_whichever_side_finds_it(db, clock):
    calls: list[tuple[str, list[str]]] = []
    queued: list = []
    svc = Ensemble(db, judge=_model_judge(calls), clock=clock, background=queued.append)
    t = Team(svc)

    def run() -> None:
        while queued:
            queued.pop(0)()

    _focus(svc, t, "mike", "Receipts are a cent short")
    run()
    _focus(svc, t, "sara", "EU cart totals don't match accounting")
    run()
    # mike's work drifts and is judged again: the same pair, so neither hears it twice
    clock.advance(60)
    svc.activity.record_edit(t.m("mike"), t.s("mike"), "shop/pricing.py", ["price_with_tax"])
    run()
    assert len(calls) == 2
    overlap = [n for name in ("sara", "mike") for n in t.inbox(name) if n["kind"] == "intent_overlap"]
    assert sorted(n["member_id"] for n in overlap) == sorted([t.m("sara")["id"], t.m("mike")["id"]])
