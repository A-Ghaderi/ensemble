"""The local ledger behind ``ensemble report``: where it lives, what it keeps, and that it never fails."""

from __future__ import annotations

import subprocess
from pathlib import Path

from ensemble.client import ledger


def _repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=path, check=True,
    )  # fmt: skip
    return path


def test_entries_are_kept_in_the_shared_git_dir_and_read_back_by_time(tmp_path):
    repo = _repo(tmp_path / "repo")
    ledger.record(str(repo), {"kind": "hook", "chars": 10}, now=100.0)
    ledger.record(str(repo), {"kind": "mcp", "chars": 5}, now=200.0)
    assert [e["kind"] for e in ledger.read(str(repo))] == ["hook", "mcp"]
    assert [e["at"] for e in ledger.read(str(repo), since=150.0)] == [200.0]
    assert (repo / ".git" / ledger.FILE).exists()

    # a linked worktree writes to the same ledger
    worktree = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(worktree)], cwd=repo, check=True)
    assert Path(ledger.git_common_dir(str(worktree))).resolve() == (repo / ".git").resolve()
    ledger.record(str(worktree), {"kind": "land", "code": 0}, now=300.0)
    assert [e["kind"] for e in ledger.read(str(repo))] == ["hook", "mcp", "land"]


def test_recording_never_raises_and_damaged_lines_are_skipped(tmp_path, monkeypatch):
    ledger.record(str(tmp_path / "not-a-repo"), {"kind": "hook"})  # no git dir: nothing happens
    ledger.record(None, {"kind": "hook"})
    repo = _repo(tmp_path / "repo")
    ledger.record(str(repo), {"kind": object()})  # not JSON: dropped
    with open(repo / ".git" / ledger.FILE, "w") as f:
        f.write('{"at": 1, "kind": "hook"}\nnot json\n[1, 2]\n{"kind": "no time"}\n')
    assert list(ledger.read(str(repo))) == [{"at": 1, "kind": "hook"}]
    (repo / ".git" / ledger.FILE).chmod(0o400)
    ledger.record(str(repo), {"kind": "hook"})  # read-only: still no exception
    (repo / ".git" / ledger.FILE).chmod(0o600)


def test_a_full_ledger_drops_its_older_half(tmp_path, monkeypatch):
    repo = _repo(tmp_path / "repo")
    monkeypatch.setattr(ledger, "MAX_BYTES", 2000)
    for i in range(100):
        ledger.record(str(repo), {"kind": "hook", "n": i}, now=float(i))
    kept = [e["n"] for e in ledger.read(str(repo))]
    assert (repo / ".git" / ledger.FILE).stat().st_size <= 2000 + 100
    assert kept == list(range(kept[0], 100))
    assert kept[0] > 0


def test_output_chars_counts_everything_a_hook_puts_before_the_agent():
    assert ledger.output_chars(None) == 0
    assert ledger.output_chars({"hookSpecificOutput": {"additionalContext": "abc"}}) == 3
    assert ledger.output_chars({"hookSpecificOutput": {"permissionDecisionReason": "no"}}) == 2
    assert ledger.output_chars({"decision": "block", "reason": "look first"}) == 10


def test_an_mcp_tool_result_is_recorded_by_size_not_text(tmp_path):
    from ensemble.integrations.mcp.server import _ToolFunction

    repo = _repo(tmp_path / "repo")

    def team_status() -> str:
        return "bob is rewriting billing"

    assert _ToolFunction(team_status, str(repo))() == "bob is rewriting billing"
    (entry,) = ledger.read(str(repo))
    assert (entry["kind"], entry["tool"], entry["chars"]) == ("mcp", "team_status", 24)
    assert "billing" not in (repo / ".git" / ledger.FILE).read_text()
