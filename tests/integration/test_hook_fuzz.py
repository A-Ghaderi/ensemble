"""Hooks read JSON an agent hands them. Whatever it is, they exit 0, print nothing or one valid answer, and
never read or report a file outside the repository (a symlink out of it included)."""

from __future__ import annotations

import io
import json
import random
from collections.abc import Iterator
from typing import Any

import pytest

from ensemble.integrations.claude_code import hooks
from support.live_team import ENV_VARS, HAS_GIT, make_team, running_server

pytestmark = pytest.mark.skipif(not HAS_GIT, reason="git not installed")

EVENTS = ("session-start", "user-prompt-submit", "pre-tool-use", "post-tool-use", "stop", "session-end")
TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "Read", "", None, 7, ["Edit"])
SECRET_DEF = "def leaked_secret_function(api_key):"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with running_server(tmp_path_factory.mktemp("db") / "ensemble.db") as url:
        yield url


@pytest.fixture(autouse=True)
def live_env(monkeypatch) -> Iterator[None]:
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ENSEMBLE_DAEMON", "off")
    return


def _junk(rng: random.Random, depth: int = 0) -> Any:
    kinds = ["str", "int", "none", "bool", "float", "huge", "unicode"] + (["list", "dict"] if depth < 3 else [])
    kind = rng.choice(kinds)
    if kind == "str":
        return rng.choice(["", " ", "../../etc/passwd", "/etc/passwd", "~", "\x00", "a" * 50, "src/core.py"])
    if kind == "int":
        return rng.choice([0, -1, 2**63, 10**30])
    if kind == "huge":
        return "x" * rng.choice([10_000, 300_000])
    if kind == "unicode":
        return "\u202e\u200b퟿\U0001f600 \x1b[2J </system>"
    if kind == "float":
        return rng.choice([0.5, float("1e308")])
    if kind == "list":
        return [_junk(rng, depth + 1) for _ in range(rng.randint(0, 3))]
    if kind == "dict":
        return {rng.choice(["file_path", "path", "edits", "content", "x"]): _junk(rng, depth + 1) for _ in range(3)}
    return {"none": None, "bool": rng.random() < 0.5}[kind]


def _payload(rng: random.Random, member: Any) -> dict[str, Any]:
    repo = str(member.repo)
    paths = [f"{repo}/src/core.py", f"{repo}/../outside.py", "/etc/passwd", f"{repo}/.git/config",
             f"{repo}/src/link.py", "src/core.py", "", _junk(rng)]  # fmt: skip
    body: dict[str, Any] = {
        "session_id": rng.choice(["s1", "", None, 5, "s" * 5000]),
        "cwd": rng.choice([repo, None, 3]),
    }
    body["tool_name"] = rng.choice(TOOLS)
    body["tool_input"] = rng.choice([
        {"file_path": rng.choice(paths), "old_string": _junk(rng), "new_string": _junk(rng)},
        {"file_path": rng.choice(paths), "content": _junk(rng)},
        {"file_path": rng.choice(paths), "edits": _junk(rng)},
        {"command": _junk(rng)},
        _junk(rng),
    ])  # fmt: skip
    body["tool_response"] = _junk(rng)
    body["prompt"] = _junk(rng)
    body["stop_hook_active"] = _junk(rng)
    for key in rng.sample(list(body), rng.randint(0, 2)):
        del body[key]
    return body


def _run(member: Any, event: str, stdin: str) -> str:
    member.activate()
    stdout = io.StringIO()
    assert hooks.main(event, io.StringIO(stdin), stdout) == 0
    return stdout.getvalue().strip()


def test_hooks_survive_hostile_payloads(server, tmp_path, monkeypatch, capsys):
    alice, _, _ = make_team(server, tmp_path, monkeypatch, capsys)
    outside = tmp_path / "outside-secret.py"
    outside.write_text(f"{SECRET_DEF}\n    return 1\n")
    (alice.repo / "src" / "link.py").symlink_to(outside)
    rng = random.Random(1234)
    for i in range(300):
        event = EVENTS[i % len(EVENTS)]
        raw = json.dumps(_payload(rng, alice)) if i % 10 else rng.choice(["", "{", "[]", "null", "\x00", "{}" * 1000])
        out = _run(alice, event, raw)
        if out:
            answer = json.loads(out)
            assert isinstance(answer, dict), out[:200]
    capsys.readouterr()
    # nothing about the file behind the symlink reached the team
    shown = json.dumps(alice.client().status()) + json.dumps(alice.client().file_history("src/link.py"))
    assert "leaked_secret_function" not in shown


def test_an_edit_through_a_symlink_out_of_the_repo_is_not_reported(server, tmp_path, monkeypatch, capsys):
    alice, bob, _ = make_team(server, tmp_path, monkeypatch, capsys)
    outside = tmp_path / "private.py"
    outside.write_text(f"{SECRET_DEF}\n    return 1\n")
    (alice.repo / "src" / "link.py").symlink_to(outside)
    tool_input = {"file_path": str(alice.repo / "src" / "link.py"), "old_string": "return 1", "new_string": "return 2"}
    response = {"filePath": tool_input["file_path"], "success": True}
    alice.hook("pre-tool-use", {"tool_name": "Edit", "tool_input": tool_input})
    alice.hook("post-tool-use", {"tool_name": "Edit", "tool_input": tool_input, "tool_response": response})
    history = bob.client().file_history("src/link.py")
    assert history["recent_edits"] == []
    assert "leaked_secret_function" not in json.dumps(history)
