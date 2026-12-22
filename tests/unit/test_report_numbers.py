"""``ensemble report``'s arithmetic, from a made-up ledger and server answers."""

from __future__ import annotations

from ensemble.cli.commands import report
from ensemble.cli.commands.land import CONFLICT, LANDED, REMOVED_IN_USE

T = 1_000_000.0


def hook(at, event="pre-tool-use", chars=0, **note):
    return {"kind": "hook", "at": T + at, "event": event, "chars": chars, "session": "s1", **note}


def land(at, code, files, conflicted=()):
    return {"kind": "land", "at": T + at, "code": code, "files": list(files), "conflicted": list(conflicted)}


def build(entries, **kw):
    return report.build(entries, me="bob", since=T, until=T + 7 * report.DAY, **kw)


def test_every_prediction_ends_avoided_caught_happened_or_not_landed_yet():
    collisions = [
        {"kind": "merge", "actor": None, "path": "a.py", "others": ["alice", "bob"], "at": T + 10},
        {"kind": "warned", "actor": "bob", "path": "b.py", "others": ["carol"], "at": T + 20},
        {"kind": "blocked", "actor": "bob", "path": "c.py", "others": ["alice"], "at": T + 30},
        {"kind": "handoff", "actor": "alice", "path": "d.py", "others": ["bob"], "at": T + 40},
        {"kind": "warned", "actor": "alice", "path": "e.py", "others": ["bob"], "at": T + 50},  # alice was warned
    ]
    entries = [
        land(5, LANDED, ["a.py"]),  # before the prediction: says nothing about it
        land(100, CONFLICT, ["a.py", "b.py"], conflicted=["b.py"]),
        land(200, LANDED, ["a.py", "b.py"]),
        land(300, REMOVED_IN_USE, ["c.py"]),
    ]
    r = build(entries, digest={"collisions": collisions})
    outcome = {p["path"]: p["outcome"] for p in r["conflicts"]["files"]}
    assert outcome == {"a.py": "avoided", "b.py": "happened", "c.py": "caught at landing", "d.py": "not landed yet"}
    c = r["conflicts"]
    assert (c["predicted"], c["avoided"], c["happened"], c["caught_at_landing"], c["not_landed_yet"]) == (4, 1, 1, 1, 1)
    who = {p["path"]: p["with"] for p in r["conflicts"]["files"]}
    assert who == {"a.py": ["alice"], "b.py": ["carol"], "c.py": ["alice"], "d.py": ["alice"]}
    assert r["landings"] == {
        "attempts": 4, "landed": 2, "rebase_conflicts": 1, "caught_by_ensemble": 1, "tests_failed": 0, "no_turn": 0,
    }  # fmt: skip


def test_a_warned_edit_counts_as_made_only_if_that_session_edits_the_file_soon_after():
    entries = [
        hook(0, decision="warn", path="x.py"),
        hook(5, event="post-tool-use", edit=True, path="x.py"),  # made
        hook(100, decision="warn", path="y.py"),
        hook(100 + report.FOLLOW_WINDOW + 1, event="post-tool-use", edit=True, path="y.py"),  # too late
        hook(2000, decision="warn", path="z.py"),
        {**hook(2001, event="post-tool-use", edit=True, path="z.py"), "session": "other"},  # someone else
        hook(3000, decision="deny", path="w.py"),
        hook(4000, decision="allow", path="v.py"),
    ]
    checks = build(entries)["checks"]
    assert checks == {"checked": 5, "edits": 3, "warned": 3, "warned_files": 3, "warned_not_made": 2, "blocked": 1}
    predicted = {p["path"]: p["kinds"] for p in build(entries)["conflicts"]["files"]}
    assert predicted == {"x.py": ["warned"], "y.py": ["warned"], "z.py": ["warned"], "w.py": ["blocked"]}


def test_context_is_counted_in_tokens_and_dollars_and_only_inside_the_window():
    entries = [
        hook(0, event="session-start", chars=4000),
        hook(10, event="post-tool-use", chars=400),
        {"kind": "mcp", "at": T + 20, "tool": "team_status", "chars": 1600},
        hook(-10, event="session-start", chars=99999),  # before the window
    ]
    ctx = build(entries, price=2.0)["context"]
    assert (ctx["messages"], ctx["chars"], ctx["tokens"]) == (3, 6000, 1500)
    assert ctx["cost_usd"] == round(1500 / 1e6 * 2.0, 4)
    assert ctx["by_source"][0] == {"source": "session briefings", "tokens": 1000}
    assert {s["source"] for s in ctx["by_source"]} == {"session briefings", "updates after edits", "MCP tool results"}


def test_paths_from_another_repository_of_the_project_are_matched_without_its_prefix():
    collisions = [{"kind": "merge", "actor": "bob", "path": "web/app.py", "others": ["alice"], "at": T + 1}]
    r = build([land(10, LANDED, ["app.py"])], digest={"collisions": collisions}, repo="web")
    assert r["conflicts"]["files"][0]["path"] == "app.py"
    assert r["conflicts"]["avoided"] == 1


def test_without_the_server_the_team_part_is_missing_and_said_so():
    r = build([hook(0, event="session-start", chars=40)])
    assert r["team"] is None
    text = "\n".join(report.render(r))
    assert "didn't answer" in text
    assert "None predicted for you" in text


def test_teammates_strings_are_cleaned_before_they_are_shown():
    collisions = [{"kind": "merge", "actor": "bob", "path": "a.py", "others": ["eve\x1b[2J\u202e"], "at": T + 1}]
    digest = {"collisions": collisions, "members": [{"name": "eve\x1b]0;pwned\x07", "edits": 1}]}
    text = "\n".join(report.render(build([], digest=digest, feedback={})))
    for bad in ("\x1b", "\u202e", "\x07"):
        assert bad not in text
