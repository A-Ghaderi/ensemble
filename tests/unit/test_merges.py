from __future__ import annotations

import pytest

from ensemble.server.merges import describe_lines, overlapping, predict, touches


def ws(wid, member, files, *, name=None, branch="feat"):
    return {
        "id": wid,
        "project_id": "p",
        "member_id": member,
        "member_name": name or member,
        "key": wid,
        "host": "h",
        "root": f"/{wid}",
        "branch": branch,
        "base_ref": "origin/main",
        "base_commit": "abc",
        "head": "def",
        "files": files,
        "updated_at": 1.0,
    }


def change(ranges=(), symbols=(), status="modified", blob="b1"):
    return {"status": status, "ranges": [list(r) for r in ranges], "symbols": list(symbols), "base_blob": blob}


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ((10, 12), (12, 14), True),  # adjacent: no unchanged line between
        ((10, 12), (13, 14), False),  # one unchanged line (12) between
        ((10, 10), (10, 10), True),  # two insertions at the same place
        ((10, 10), (10, 11), True),  # insertion right before a changed line
        ((10, 10), (11, 12), False),  # insertion one line above another change
        ((5, 20), (8, 9), True),
    ],
)
def test_touches(a, b, expected):
    assert touches(a, b) is expected
    assert touches(b, a) is expected


def test_overlapping_and_describe():
    mine, theirs = overlapping([[1, 3], [40, 61]], [[45, 59], [100, 101]])
    assert mine == [[40, 61]]
    assert theirs == [[45, 59]]
    assert describe_lines([[40, 61], [72, 73], [9, 9]]) == "lines 40–60, 72, insertion at 9"
    assert describe_lines([]) == "the file"
    assert describe_lines([[1, 2]] * 5).endswith("(+2 more)")


def test_same_base_overlapping_lines_is_certain():
    a = ws("A", "aref", {"x.py": change([(40, 61)], ["compute"])})
    b = ws("B", "sara", {"x.py": change([(45, 59)], ["compute"])})
    (risk,) = predict(a, [b])
    assert (risk["kind"], risk["confidence"], risk["severity"]) == ("lines", "certain", "high")
    assert risk["mine"] == [[40, 61]]
    assert risk["theirs"] == [[45, 59]]
    assert "sara" in risk["message"]
    assert "lines 40–60" in risk["message"]
    assert "45–58" in risk["message"]


def test_same_base_disjoint_lines_is_clean():
    a = ws("A", "aref", {"x.py": change([(1, 5)], ["a"])})
    b = ws("B", "sara", {"x.py": change([(50, 55)], ["a"])})  # same symbol name, far apart: lines decide
    assert predict(a, [b]) == []


def test_different_base_falls_back_to_symbols():
    a = ws("A", "aref", {"x.py": change([(1, 5)], ["Invoice.total"], blob="b1")})
    same = ws("B", "sara", {"x.py": change([(80, 90)], ["Invoice.total"], blob="b2")})
    other = ws("C", "mike", {"x.py": change([(1, 5)], ["render"], blob="b2")})
    unknown = ws("D", "lena", {"x.py": change([(1, 5)], [], blob="b2")})
    risks = {r["member"]: r for r in predict(a, [same, other, unknown])}
    assert (risks["sara"]["kind"], risks["sara"]["confidence"]) == ("symbols", "likely")
    assert "mike" not in risks  # different functions from different bases: not reported
    assert (risks["lena"]["kind"], risks["lena"]["confidence"], risks["lena"]["severity"]) == (
        "file",
        "possible",
        "medium",
    )


@pytest.mark.parametrize(
    ("sa", "sb", "kind"),
    [
        ("added", "added", "add_add"),
        ("deleted", "modified", "delete_modify"),
        ("modified", "deleted", "delete_modify"),
        ("binary", "binary", "binary"),
        ("binary", "modified", "binary"),
    ],
)
def test_whole_file_cases(sa, sb, kind):
    a = ws("A", "aref", {"f": change(status=sa, blob=None)})
    b = ws("B", "sara", {"f": change(status=sb, blob=None)})
    (risk,) = predict(a, [b])
    assert risk["kind"] == kind
    assert risk["severity"] == "high"


def test_identical_results_merge_cleanly_whatever_the_changes():
    same = {"status": "added", "ranges": [], "symbols": [], "base_blob": None, "blob": "c0ffee"}
    assert predict(ws("A", "aref", {"cfg.json": same}), [ws("B", "sara", {"cfg.json": dict(same)})]) == []
    # the same edit on both sides (e.g. a cherry-picked fix): overlapping lines, identical content
    a = {**change([(4, 6)], ["f"]), "blob": "beef"}
    b = {**change([(4, 6)], ["f"]), "blob": "beef"}
    assert predict(ws("A", "aref", {"m.py": a}), [ws("B", "sara", {"m.py": b})]) == []
    # different new contents: a certain add/add conflict; unknown contents: only likely
    other = {**same, "blob": "decaf"}
    (risk,) = predict(ws("A", "aref", {"cfg.json": same}), [ws("B", "sara", {"cfg.json": other})])
    assert (risk["kind"], risk["confidence"]) == ("add_add", "certain")
    unknown = {**same, "blob": None}
    (risk,) = predict(ws("A", "aref", {"cfg.json": same}), [ws("B", "sara", {"cfg.json": unknown})])
    assert (risk["kind"], risk["confidence"]) == ("add_add", "likely")


def test_a_teammate_behind_is_compared_on_the_shared_branch_tip():
    # sara is up to date (her base is the tip, blob "t"); aref's base is older ("b1") but he fetched,
    # so his daemon also reports his lines mapped onto the tip
    aref = {**change([(10, 11)], ["f"]), "tip_blob": "t", "tip_ranges": [[14, 15]]}
    sara_touching = change([(14, 16)], ["g"], blob="t")
    sara_elsewhere = change([(30, 31)], ["f"], blob="t")
    (risk,) = predict(ws("A", "aref", {"m.py": aref}), [ws("B", "sara", {"m.py": sara_touching})])
    assert (risk["kind"], risk["confidence"]) == ("lines", "likely")
    assert risk["mine"] == [[14, 15]]
    assert "latest version" in risk["message"]
    # same function name, but the lines are far apart on the shared version: git merges it
    assert predict(ws("A", "aref", {"m.py": aref}), [ws("B", "sara", {"m.py": sara_elsewhere})]) == []
    # seen from sara's side, the same comparison holds
    (risk,) = predict(ws("B", "sara", {"m.py": sara_touching}), [ws("A", "aref", {"m.py": aref})])
    assert risk["theirs"] == [[14, 15]]


def test_both_deleted_is_clean_and_self_is_skipped():
    a = ws("A", "aref", {"f": change(status="deleted")})
    b = ws("B", "sara", {"f": change(status="deleted")})
    assert predict(a, [b]) == []
    assert predict(a, [a]) == []


def test_other_checkout_of_same_member_is_labelled():
    a = ws("A", "aref", {"x.py": change([(1, 3)])})
    b = ws("B", "aref", {"x.py": change([(2, 4)])})
    (risk,) = predict(a, [b])
    assert "your other checkout" in risk["message"]


def test_risks_sorted_by_severity():
    a = ws("A", "aref", {"a.py": change([(1, 2)], blob="x"), "b.py": change([(1, 2)])})
    b = ws("B", "sara", {"a.py": change([(1, 2)], blob="y"), "b.py": change([(1, 2)])})
    assert [r["severity"] for r in predict(a, [b])] == ["high", "medium"]
