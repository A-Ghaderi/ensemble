"""Workspaces (unmerged work per checkout), merge-risk announcements, and their effect on checks."""

from __future__ import annotations

import pytest

from ensemble.server.api.errors import status_code_for
from ensemble.server.errors import EnsembleError


def mod(ranges, symbols=(), blob="blob1"):
    return {"status": "modified", "ranges": [list(r) for r in ranges], "symbols": list(symbols), "base_blob": blob}


def report(team, name, key, changes, root=None, branch=None):
    return team.svc.workspaces.report(
        team.m(name),
        key,
        files=changes,
        root=root or f"/home/{name}/shop",
        branch=branch or f"{name}/work",
        base_commit="base1",
    )


def kinds(notes):
    return [n["kind"] for n in notes]


def test_report_replaces_previous_state(team):
    first = report(team, "sara", "laptop", {"billing/invoice.py": mod([(40, 61)], ["compute_tax"])})
    assert first["risks"] == []
    assert first["notified"] == 0
    second = report(team, "sara", "laptop", {"./billing/tax.py": mod([(1, 2)])})
    assert second["workspace"]["id"] == first["workspace"]["id"]
    assert set(second["workspace"]["files"]) == {"billing/tax.py"}  # normalized, replaced (not merged)
    assert len(team.svc.workspaces.recent(team.pid)) == 1


def test_overlap_notifies_both_sides_once(team):
    report(team, "sara", "s1", {"billing/invoice.py": mod([(45, 59)], ["compute_tax"])})
    out = report(team, "aref", "a1", {"billing/invoice.py": mod([(40, 61)], ["compute_tax"])})
    (risk,) = out["risks"]
    assert (risk["member"], risk["kind"], risk["confidence"]) == ("sara", "lines", "certain")
    assert out["notified"] == 2
    aref_note = team.inbox("aref", session=False)[-1]
    sara_note = team.inbox("sara", session=False)[-1]
    assert aref_note["kind"] == sara_note["kind"] == "merge_risk"
    assert "with sara" in aref_note["title"]
    assert "with aref" in sara_note["title"]
    assert "Your lines 45–58" in sara_note["body"]  # each side sees its own perspective
    # reporting again (as the daemon does every few seconds) doesn't re-announce
    again = report(team, "aref", "a1", {"billing/invoice.py": mod([(40, 62)], ["compute_tax"])})
    assert again["risks"]
    assert again["notified"] == 0
    events = [e for e in team.svc.views.events(team.pid, 0, 500) if e["type"] == "merge.predicted"]
    assert len(events) == 1
    assert events[0]["payload"]["members"] == ["aref", "sara"]


def test_possible_risks_are_listed_but_not_announced(team):
    report(team, "sara", "s1", {"x.py": mod([(1, 2)], [], blob="old")})
    out = report(team, "aref", "a1", {"x.py": mod([(1, 2)], [], blob="new")})
    assert [r["confidence"] for r in out["risks"]] == ["possible"]
    assert out["notified"] == 0
    assert [r["path"] for r in team.svc.workspaces.risks(team.m("aref"))] == ["x.py"]
    assert [r["member"] for r in team.svc.workspaces.risks(team.m("sara"))] == ["aref"]


def test_stale_workspaces_are_ignored(team, clock):
    report(team, "sara", "s1", {"x.py": mod([(1, 2)])})
    clock.advance(hours=15 * 24)
    assert report(team, "aref", "a1", {"x.py": mod([(1, 2)])})["risks"] == []


def test_validation(team):
    def code(changes, key="k"):
        with pytest.raises(EnsembleError) as e:
            report(team, "aref", key, changes)
        return status_code_for(e.value)

    assert code({}, key="bad key!") == 422
    assert code({"x.py": {"status": "renamed", "ranges": []}}) == 422
    assert code({"x.py": {"status": "modified", "ranges": [[5, 2]]}}) == 422
    assert code({"x.py": {"status": "modified", "ranges": [[0, 2]]}}) == 422
    assert code({"x.py": {"status": "modified", "ranges": [[1, 2, 3]]}}) == 422


def test_check_warns_about_unmerged_work_in_another_checkout(team):
    # sara's checkout has unmerged changes to compute_tax; aref's agent is about to edit it
    report(team, "sara", "s1", {"billing/invoice.py": mod([(45, 59)], ["compute_tax"])})
    hit = team.svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"))
    (conflict,) = [c for c in hit["conflicts"] if c["kind"] == "merge"]
    assert conflict["severity"] == "high"
    assert "unmerged changes to `compute_tax`" in conflict["message"]
    assert "sara/work" in conflict["message"]
    assert hit["decision"] == "warn"  # guarded: a merge risk informs, it doesn't block
    # a different function: git merges that cleanly, so no signal
    other = team.svc.activity.check(team.m("aref"), "billing/invoice.py", ["render_pdf"], team.s("aref"))
    assert not [c for c in other["conflicts"] if c["kind"] == "merge"]
    # unknown symbols on the editing side: a medium heads-up with the line ranges
    vague = team.svc.activity.check(team.m("aref"), "billing/invoice.py", [], team.s("aref"))
    (medium,) = [c for c in vague["conflicts"] if c["kind"] == "merge"]
    assert medium["severity"] == "medium"
    assert "lines 45–58" in medium["message"]


def test_check_ignores_the_callers_own_checkout(team):
    report(team, "aref", "a1", {"x.py": mod([(1, 2)], ["f"])}, root="/home/aref/shop")  # the session's cwd
    report(team, "aref", "a2", {"x.py": mod([(1, 2)], ["f"])}, root="/home/aref/other-clone")
    hit = team.svc.activity.check(team.m("aref"), "x.py", ["f"], team.s("aref"))
    (conflict,) = [c for c in hit["conflicts"] if c["kind"] == "merge"]
    assert "your other checkout" in conflict["message"]  # only the second clone is "someone else"
    # without a session we can't tell which checkout is calling: all of the member's are skipped
    assert not team.svc.activity.check(team.m("aref"), "x.py", ["f"])["conflicts"]


def test_strict_policy_blocks_on_same_function(team):
    team.svc.projects.update_settings(team.m("aref"), {"policy": "strict"})
    report(team, "sara", "s1", {"x.py": mod([(1, 2)], ["f"])})
    assert team.svc.activity.check(team.m("mike"), "x.py", ["f"], team.s("mike"))["decision"] == "deny"


def test_deleted_elsewhere_is_high(team):
    report(team, "sara", "s1", {"old.py": {"status": "deleted", "ranges": []}})
    hit = team.svc.activity.check(team.m("mike"), "old.py", [], team.s("mike"))
    assert [(c["kind"], c["severity"]) for c in hit["conflicts"]] == [("merge", "high")]
    assert "deleted" in hit["conflicts"][0]["message"]


def test_merge_signal_replaces_a_duplicate_edit_signal(team):
    # sara edits compute_tax (recent edit) and her checkout reports the same unmerged change
    team.svc.activity.record_edit(team.m("sara"), team.s("sara"), "x.py", ["compute_tax"])
    report(team, "sara", "s1", {"x.py": mod([(1, 2)], ["compute_tax"])})
    hit = team.svc.activity.check(team.m("aref"), "x.py", ["compute_tax"], team.s("aref"))
    assert [c["kind"] for c in hit["conflicts"] if c["member"] == "sara"] == ["merge"]


def test_mark_delivered_is_scoped_to_the_member(team):
    team.svc.notifications.send_message(team.m("aref"), "sara", "hello")
    (note,) = team.inbox("sara", session=False)
    assert team.svc.notifications.mark_delivered(team.m("mike"), [note["id"]]) == 0  # not mike's
    assert team.svc.notifications.mark_delivered(team.m("sara"), [note["id"]]) == 1
    assert team.inbox("sara", session=False) == []
    assert team.svc.notifications.read_since(team.m("sara"), 0) == [note["id"]]
    assert kinds(team.svc.notifications.created_after(team.m("sara"), 0)) == ["message"]
