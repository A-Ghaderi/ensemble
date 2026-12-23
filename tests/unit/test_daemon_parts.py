"""The daemon's parts in isolation: diff parsing, working sets on real repos, the watcher, inbox, outbox, SSE."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

if sys.platform == "win32":  # the daemon is POSIX-only (unix sockets): see the README's Windows note
    pytest.skip("the daemon is POSIX-only", allow_module_level=True)

from ensemble.client import ApiError, Unreachable
from ensemble.daemon import gitstate, sse
from ensemble.daemon.gitstate import Git, merge_intervals, parse_diff, working_set
from ensemble.daemon.inbox import Inbox
from ensemble.daemon.outbox import Outbox
from ensemble.daemon.server import status_text
from ensemble.daemon.watcher import DEBOUNCE, EDITED_GRACE, Watcher
from support.team import FakeClock

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env={**os.environ, **GIT_ENV}
    ).stdout


MODULE = "def alpha():\n    return 1\n\n\ndef beta():\n    return 2\n\n\ndef gamma():\n    return 3\n"


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of an ``origin`` with one commit on ``main``, checked out on a feature branch."""
    origin = tmp_path / "origin"
    origin.mkdir()
    sh(origin, "init", "-q", "-b", "main")
    (origin / "mod.py").write_text(MODULE)
    (origin / "notes.txt").write_text("one\ntwo\nthree\n")
    (origin / "logo.bin").write_bytes(b"\x00\x01\x02")
    sh(origin, "add", ".")
    sh(origin, "commit", "-qm", "init")
    work = tmp_path / "work"
    sh(tmp_path, "clone", "-q", str(origin), str(work))
    sh(work, "checkout", "-qb", "feature")
    return work


# --------------------------------------------------------------------------- diff parsing


DIFF = """\
diff --git a/a.py b/a.py
index 1..2 100644
--- a/a.py
+++ b/a.py
@@ -3,2 +3,4 @@ def f():
-x
-y
+x2
+y2
+z2
+w2
@@ -10,0 +13,2 @@ def g():
+inserted
+lines
@@ -20 +23 @@
-one
+uno
diff --git a/new.py b/new.py
new file mode 100644
index 0..3
--- /dev/null
+++ b/new.py
@@ -0,0 +1,2 @@
+a
+b
diff --git a/gone.py b/gone.py
deleted file mode 100644
--- a/gone.py
+++ /dev/null
@@ -1,3 +0,0 @@
-a
-b
-c
diff --git a/img.png b/img.png
index 4..5 100644
Binary files a/img.png and b/img.png differ
"""


def test_parse_diff_maps_hunks_to_base_ranges():
    files = {f.path: f for f in parse_diff(DIFF)}
    a = files["a.py"]
    assert a.status == "modified"
    # replace 2 lines at 3 → [3, 5); insertion after line 10 → point at 11; one-line hunk at 20 → [20, 21)
    assert a.base_ranges == [[3, 5], [11, 11], [20, 21]]
    assert a.new_ranges == [(3, 6), (13, 14), (23, 23)]
    assert files["new.py"].status == "added"
    assert files["gone.py"].status == "deleted"
    assert files["gone.py"].base_ranges == [[1, 4]]
    assert files["img.png"].status == "binary"


def test_merge_intervals_keeps_insertion_points():
    assert merge_intervals([[5, 9], [1, 3], [8, 12], [3, 3], [20, 20]]) == [[1, 3], [3, 3], [5, 12], [20, 20]]
    assert merge_intervals([]) == []


# --------------------------------------------------------------------------- working sets on real repos


@needs_git
def test_working_set_covers_commits_staged_unstaged_and_untracked(clone: Path):
    (clone / "mod.py").write_text(MODULE.replace("return 2", "return 20"))
    sh(clone, "commit", "-qam", "beta")  # committed, unmerged
    (clone / "notes.txt").write_text("one\nTWO\nthree\n")
    sh(clone, "add", "notes.txt")  # staged
    (clone / "logo.bin").write_bytes(b"\x00\x09\x02")  # unstaged binary
    (clone / "fresh.py").write_text("def new():\n    pass\n")  # untracked
    (clone / ".gitignore").write_text("*.log\n")
    (clone / "debug.log").write_text("ignored")

    ws = working_set(Git(str(clone)))
    assert ws.branch == "feature"
    assert ws.base_ref == "origin/main"
    assert ws.base_commit == sh(clone, "rev-parse", "origin/main").strip()
    assert set(ws.files) == {"mod.py", "notes.txt", "logo.bin", "fresh.py", ".gitignore"}
    mod = ws.files["mod.py"]
    assert mod["status"] == "modified"
    assert mod["ranges"] == [[6, 7]]
    assert mod["symbols"] == ["beta"]
    assert mod["base_blob"] == sh(clone, "rev-parse", "origin/main:mod.py").strip()
    assert ws.files["notes.txt"]["ranges"] == [[2, 3]]
    assert ws.files["logo.bin"]["status"] == "binary"
    assert ws.files["fresh.py"]["status"] == "added"
    assert ws.files["fresh.py"]["blob"] == sh(clone, "hash-object", "fresh.py").strip()
    assert ws.files["mod.py"]["blob"] == sh(clone, "rev-parse", "HEAD:mod.py").strip()  # committed content
    report = ws.report("laptop", str(clone))
    assert report["host"] == "laptop"
    assert report["files"] is ws.files


@needs_git
def test_working_set_base_moves_with_fetch_and_respects_configured_base(clone: Path, tmp_path: Path):
    first = working_set(Git(str(clone)))
    origin = tmp_path / "origin"
    (origin / "notes.txt").write_text("one\ntwo\nthree\nfour\n")
    sh(origin, "commit", "-qam", "more")
    sh(clone, "fetch", "-q")
    # our branch didn't merge it: the merge-base stays, so the report is unchanged
    assert working_set(Git(str(clone))).base_commit == first.base_commit
    sh(origin, "checkout", "-qb", "release")
    sh(clone, "fetch", "-q")
    assert working_set(Git(str(clone)), "origin/release").base_ref == "origin/release"


@needs_git
def test_working_set_behind_the_tip_maps_its_lines_onto_it(clone: Path, tmp_path: Path):
    origin = tmp_path / "origin"
    # upstream inserts 3 lines at the top of mod.py after our clone branched
    (origin / "mod.py").write_text("import os\nimport sys\n\n" + MODULE)
    sh(origin, "commit", "-qam", "imports")
    sh(clone, "fetch", "-q")
    (clone / "mod.py").write_text(MODULE.replace("return 3", "return 30"))  # line 10 at our base
    entry = working_set(Git(str(clone))).files["mod.py"]
    assert entry["ranges"] == [[10, 11]]
    assert entry["tip_ranges"] == [[13, 14]]  # the same line on the tip, 3 lines further down
    assert entry["tip_blob"] == sh(clone, "rev-parse", "origin/main:mod.py").strip()


@needs_git
def test_working_set_without_a_remote_compares_with_head(tmp_path: Path):
    repo = tmp_path / "solo"
    repo.mkdir()
    sh(repo, "init", "-q", "-b", "trunk")
    (repo / "x.py").write_text("def x():\n    return 1\n")
    sh(repo, "add", ".")
    sh(repo, "commit", "-qm", "x")
    (repo / "x.py").write_text("def x():\n    return 2\n")
    ws = working_set(Git(str(repo)))
    assert ws.base_ref is None
    assert ws.files["x.py"]["ranges"] == [[2, 3]]
    assert ws.files["x.py"]["symbols"] == ["x"]


@needs_git
def test_caches_and_compiled_files_are_nobodys_work(tmp_path: Path):
    """From a cloud session: a test run in a repository without a .gitignore made __pycache__/*.pyc count
    as edits and claims."""
    repo = tmp_path / "plain"
    repo.mkdir()
    sh(repo, "init", "-q", "-b", "main")
    (repo / "x.py").write_text("def x():\n    return 1\n")
    sh(repo, "add", ".")
    sh(repo, "commit", "-qm", "x")
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "x.cpython-313.pyc").write_bytes(b"\x00")
    (repo / "new.py").write_text("y = 1\n")
    assert set(working_set(Git(str(repo))).files) == {"new.py"}
    assert Git(str(repo)).status_paths() == ["new.py"]


@needs_git
def test_git_errors_are_typed(tmp_path: Path):
    with pytest.raises(gitstate.GitError):
        Git(str(tmp_path)).text("status")


# --------------------------------------------------------------------------- watcher


@pytest.fixture
def watched(clone: Path) -> tuple[Watcher, FakeClock, Path]:
    clock = FakeClock(1000.0)
    watcher = Watcher(Git(str(clone)), clock)
    (clone / "notes.txt").write_text("dirty before the daemon started\n")
    assert watcher.scan() == []  # baseline: earlier work is not an edit
    return watcher, clock, clone


def _touch(path: Path, text: str) -> None:
    path.write_text(text)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))  # mtime granularity on fast FSs


@needs_git
def test_watcher_reports_an_outside_edit_once_after_it_settles(watched):
    watcher, clock, repo = watched
    _touch(repo / "mod.py", MODULE.replace("return 3", "return 30"))
    assert watcher.scan() == []  # just seen: waiting for it to settle
    clock.advance(1)
    _touch(repo / "mod.py", MODULE.replace("return 3", "return 33"))  # saved again: still one edit
    assert watcher.scan() == []
    clock.advance(DEBOUNCE)
    (edit,) = watcher.scan()
    assert edit.path == "mod.py"
    assert edit.symbols == ["gamma"]
    assert (edit.lines_added, edit.lines_removed) == (1, 1)
    clock.advance(DEBOUNCE)
    assert watcher.scan() == []  # reported once


@needs_git
def test_watcher_diffs_against_what_it_saw_last(watched):
    watcher, clock, repo = watched
    _touch(repo / "mod.py", MODULE.replace("return 1", "return 10"))
    watcher.scan()
    clock.advance(DEBOUNCE)
    assert [e.symbols for e in watcher.scan()] == [["alpha"]]
    _touch(repo / "mod.py", MODULE.replace("return 1", "return 10").replace("return 2", "return 20"))
    watcher.scan()
    clock.advance(DEBOUNCE)
    assert [e.symbols for e in watcher.scan()] == [["beta"]]  # not alpha again


@needs_git
def test_watcher_stays_silent_about_hooked_edits(watched):
    watcher, clock, repo = watched
    watcher.expect("mod.py")
    _touch(repo / "mod.py", MODULE + "\n# agent\n")
    watcher.scan()
    watcher.edited("mod.py")
    clock.advance(DEBOUNCE)
    assert watcher.scan() == []
    # a change the scan only notices after the hook said "edited" is still the agent's
    watcher.expect("notes.txt")
    _touch(repo / "notes.txt", "agent wrote this\n")
    watcher.edited("notes.txt")
    clock.advance(1)
    watcher.scan()
    clock.advance(DEBOUNCE)
    assert watcher.scan() == []
    # but once the grace period is over, the person editing the same file is noticed
    clock.advance(EDITED_GRACE)
    _touch(repo / "mod.py", MODULE + "\n# human\n")
    watcher.scan()
    clock.advance(DEBOUNCE)
    assert [e.path for e in watcher.scan()] == ["mod.py"]


@needs_git
def test_watcher_reports_new_and_deleted_files(watched):
    watcher, clock, repo = watched
    _touch(repo / "fresh.py", "def fresh():\n    pass\n")
    (repo / "logo.bin").unlink()
    watcher.scan()
    clock.advance(DEBOUNCE)
    edits = {e.path: e for e in watcher.scan()}
    assert edits["fresh.py"].symbols == []  # a brand-new file cannot collide at symbol level
    assert edits["fresh.py"].lines_added == 2
    assert edits["logo.bin"].deleted


# --------------------------------------------------------------------------- inbox


def note(note_id: int, severity: str = "info", session_id: str | None = None, **extra: object) -> dict:
    return {"id": note_id, "severity": severity, "session_id": session_id, "title": f"n{note_id}", **extra}


def test_inbox_hands_each_note_to_one_session():
    inbox = Inbox()
    inbox.reset()
    inbox.add(note(1))
    inbox.add(note(2, session_id="ses_b"))
    inbox.add(note(3, "high"))
    inbox.add(note(4, delivered_at=5.0))  # already shown somewhere: not pending
    inbox.ready()
    assert inbox.live
    assert inbox.count() == 3
    assert inbox.count("high") == 1
    assert [n["id"] for n in inbox.take("ses_a", "high")] == [3]
    assert [n["id"] for n in inbox.take("ses_a")] == [1]  # 2 is addressed to ses_b
    assert [n["id"] for n in inbox.take("ses_b")] == [2]
    assert inbox.take("ses_b") == []


def test_inbox_forgets_notes_read_elsewhere_and_rebuilds_on_reconnect():
    inbox = Inbox()
    inbox.reset()
    for i in (1, 2, 3):
        inbox.add(note(i))
    inbox.ready()
    inbox.read([2])
    assert inbox.count() == 2
    # reconnect: the old mirror keeps answering until the replay is complete
    inbox.reset()
    inbox.add(note(3))
    assert inbox.count() == 2
    inbox.ready()
    assert [n["id"] for n in inbox.take(None)] == [3]  # 1 was read while we were away
    inbox.offline()
    assert not inbox.live


# --------------------------------------------------------------------------- outbox


def test_outbox_retries_server_trouble_and_drops_client_errors():
    slept: list[float] = []
    box = Outbox(sleep=slept.append)
    calls: list[str] = []
    attempts = iter([Unreachable("down"), ApiError(503, "busy"), None])

    def flaky() -> None:
        calls.append("flaky")
        error = next(attempts)
        if error:
            raise error

    def rejected() -> None:
        calls.append("rejected")
        raise ApiError(422, "bad")

    box.put(flaky)
    box.put(rejected)
    box.close()
    box.run()
    assert calls == ["flaky", "flaky", "flaky", "rejected"]
    assert (box.sent, box.failed) == (1, 1)
    assert slept == [0.5, 1]


def test_outbox_keeps_only_the_newest_task_per_key():
    box = Outbox(sleep=lambda _: None)
    seen: list[int] = []
    for i in range(3):
        box.put(lambda i=i: seen.append(i), key="workspace")
    box.close()
    box.run()
    assert seen == [2]


# --------------------------------------------------------------------------- sse and status line


class _Lines(io.BytesIO):
    pass


def test_sse_parser_handles_ids_comments_and_multiline_data():
    stream = _Lines(
        b"retry: 3000\n\n"
        b": keep-alive\n\n"
        b'id: 7\nevent: notification\ndata: {"id": 7}\n\n'
        b"event: text\ndata: line one\ndata: line two\n\n"
        b'event: ready\ndata: {"last_id": 7}\n\n'
    )
    events = list(sse.events(stream))  # type: ignore[arg-type]
    assert events == [
        sse.Event("notification", {"id": 7}, "7"),
        sse.Event("text", "line one\nline two", None),
        sse.Event("ready", {"last_id": 7}, None),
    ]


def test_status_text():
    assert status_text(False, 3, 1, []) == "ensemble: offline"
    assert status_text(True, 0, 0, []) == "ensemble: in sync"
    risks = [{"path": "a.py", "member": "sara"}, {"path": "b.py", "member": "mike"}]
    assert status_text(True, 2, 1, risks) == "ensemble: 2 updates (1 urgent) · merge risk: a.py with sara +1"


def test_map_ranges_agrees_with_a_line_alignment_on_random_edits():
    """Every line upstream left alone must land exactly where it now is (and so must the gap before it)."""
    import difflib
    import random

    from ensemble.daemon.gitstate import map_ranges

    rng = random.Random(3)
    for _ in range(500):
        old = [f"l{i}" for i in range(rng.randint(1, 25))]
        new = list(old)
        for _ in range(rng.randint(1, 4)):
            i = rng.randrange(len(new) + 1)
            roll = rng.random()
            if roll < 0.4 and i < len(new):
                new[i] += "x"
            elif roll < 0.7:
                new[i:i] = [f"n{rng.randint(0, 999)}" for _ in range(rng.randint(1, 3))]
            elif i < len(new) and len(new) > 1:
                del new[i]
        hunks, same = [], {}
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
            if tag == "equal":
                same.update({i1 + k + 1: j1 + k + 1 for k in range(i2 - i1)})
            else:  # git's hunk header convention for -U0
                hunks.append((i1 + 1 if i2 > i1 else i1, i2 - i1, j1 + 1 if j2 > j1 else j1, j2 - j1))
        for line, now in same.items():
            assert map_ranges([[line, line + 1]], hunks) == [[now, now + 1]]
            assert map_ranges([[line, line]], hunks) == [[now, now]]


@needs_git
def test_watcher_notices_commits_that_change_no_file(watched):
    """A commit, pull or push leaves no file change for ``git status`` to show, but the workspace
    report must still be refreshed: otherwise teammates are warned about work that already landed."""
    watcher, clock, repo = watched
    watcher.changed = False
    watcher.scan()
    assert not watcher.changed  # nothing happened, and our own `git status` does not count
    sh(repo, "add", "notes.txt")
    sh(repo, "commit", "-qm", "notes")
    clock.advance(1)
    watcher.scan()
    assert watcher.changed


@needs_git
def test_watcher_reports_functions_a_script_removed_or_reshaped(watched):
    watcher, clock, repo = watched
    _touch(repo / "mod.py", MODULE.replace("def beta():", "def beta(x):").replace("def gamma():\n    return 3\n", ""))
    watcher.scan()
    clock.advance(DEBOUNCE)
    (edit,) = watcher.scan()
    assert edit.interface == [
        {"symbol": "beta", "kind": "changed", "before": "def beta()", "after": "def beta(x)"},
        {"symbol": "gamma", "kind": "removed", "before": "def gamma()", "after": None},
    ]
    _touch(repo / "mod.py", "")
    watcher.scan()
    clock.advance(DEBOUNCE)
    assert [c["symbol"] for c in watcher.scan()[0].interface] == ["alpha", "beta"]  # only what was still there


def _commit_as(repo: Path, email: str, message: str) -> None:
    env = {**os.environ, **GIT_ENV, "GIT_AUTHOR_EMAIL": email}
    subprocess.run(["git", "commit", "-qam", message], cwd=repo, check=True, capture_output=True, env=env)


@needs_git
def test_changes_git_brings_in_are_not_edits_but_a_quick_own_commit_is(watched):
    watcher, clock, repo = watched
    sh(repo, "config", "user.email", "me@team")
    # a pull or rebase lands a teammate's change: the file reads as their commit once git is done
    _touch(repo / "mod.py", MODULE.replace("return 2", "return 20"))
    watcher.scan()
    _commit_as(repo, "teammate@team", "their change")
    watcher.scan()
    clock.advance(DEBOUNCE)
    assert watcher.scan() == []
    # this checkout's own script edits, and commits before the edit settles: still an edit
    _touch(repo / "mod.py", MODULE.replace("return 2", "return 20").replace("return 3", "return 30"))
    watcher.scan()
    _commit_as(repo, "me@team", "my change")
    watcher.scan()
    clock.advance(DEBOUNCE)
    assert [e.symbols for e in watcher.scan()] == [["gamma"]]


@needs_git
def test_nothing_is_reported_while_a_rebase_is_under_way(watched):
    watcher, clock, repo = watched
    _touch(repo / "mod.py", MODULE.replace("return 1", "return 10"))
    watcher.scan()
    clock.advance(DEBOUNCE)
    git_dir = Path(sh(repo, "rev-parse", "--absolute-git-dir").strip())
    (git_dir / "rebase-merge").mkdir()
    assert watcher.scan() == []
    (git_dir / "rebase-merge").rmdir()
    assert [e.path for e in watcher.scan()] == ["mod.py"]  # reported once git is done


def test_the_outbox_counts_the_task_it_is_sending_until_it_returns():
    box = Outbox(sleep=lambda _: None)
    started, release = threading.Event(), threading.Event()
    box.put(lambda: (started.set(), release.wait(5)))
    worker = threading.Thread(target=box.run, daemon=True)
    worker.start()
    assert started.wait(5)
    assert len(box) == 1  # popped from the queue, but not sent yet: drain() and tests must keep waiting
    release.set()
    deadline = time.monotonic() + 5
    while len(box) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(box) == 0
    assert box.sent == 1
    box.close()
    worker.join(5)
