"""Everything that leaves a developer's machine, captured and searched.

A real server runs behind a layer that records every request (path, query, headers, body, websocket
frames). alice then works the way an agent and a person do: a prompt full of private details, edits
whose function bodies carry marker strings, a ``.env`` with a secret, a shell command with a token,
MCP tools, the CLI, and her daemon reporting an editor's edit and unmerged work. No marker may appear
in what the server received, while what Ensemble does share (paths, symbol names, the task) must.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from ensemble.client import load_config
from ensemble.daemon import gitsync
from ensemble.daemon.runtime import SUPPORTED, Runtime
from ensemble.daemon.server import Daemon
from ensemble.daemon.watcher import DEBOUNCE
from ensemble.integrations.mcp.tools import Tools
from ensemble.server.app import create_app
from support.live_team import ADMIN_TOKEN, ENV_VARS, HAS_GIT, Member, free_port, make_repo, make_team
from support.team import FakeClock

pytestmark = [
    pytest.mark.skipif(not SUPPORTED, reason="the daemon needs Unix sockets"),
    pytest.mark.skipif(not HAS_GIT, reason="git not installed"),
]

# What must never leave: each is a string that only appears in private places.
BODY = "body_canary_q7x"  # inside a function body
COMMENT = "comment-canary-q7x"  # in a comment
API_KEY = "sk-ant-api03-" + "Q7xCanaryKey0123456789abcdefABCDEF0123456789-zz"
GITHUB_TOKEN = "ghp_" + "Q7xCanary0123456789abcdefABCDEF01234"
ENV_SECRET = "env-password-q7x-Canary"
EMAIL = "canary.person.q7x@example.org"
CARD = "4111111111111111"
PASTED = "pasted_code_canary_q7x"  # code pasted after the task sentence

PROMPT = (
    f"Add VAT support to compute_tax for EU orders. My key is {API_KEY} and email {EMAIL}, "
    f"card {CARD}, see /home/carol/projects/shop for details.\n\n"
    f"```python\ndef helper():\n    return {PASTED}\n```"
)


class Capture:
    """ASGI middleware keeping the raw bytes of every request the server receives."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.parts: list[bytes] = []
        self.lock = threading.Lock()

    def add(self, data: bytes) -> None:
        with self.lock:
            self.parts.append(data)

    def blob(self) -> bytes:
        with self.lock:
            return b"\n".join(self.parts)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            self.add(f"{scope.get('method', 'WS')} {scope['path']}?".encode() + scope.get("query_string", b""))
            for name, value in scope.get("headers", []):
                self.add(name + b": " + value)

            async def recorded() -> dict[str, Any]:
                message = await receive()
                for key in ("body", "bytes"):
                    if message.get(key):
                        self.add(message[key])
                if message.get("text"):
                    self.add(message["text"].encode())
                return message

            await self.app(scope, recorded, send)
        else:
            await self.app(scope, receive, send)


@contextmanager
def capturing_server(db: Path) -> Iterator[tuple[str, Capture]]:
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        capture = Capture(create_app(db_path=str(db), admin_token=ADMIN_TOKEN))
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(capture, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            urllib.request.urlopen(url + "/api/v1/health", timeout=0.5)  # noqa: S310 (fixed http URL)
            break
        except OSError:
            time.sleep(0.05)
    try:
        yield url, capture
    finally:
        srv.should_exit = True
        thread.join(timeout=5)


@pytest.fixture(autouse=True)
def live_env(monkeypatch) -> Iterator[None]:
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ENSEMBLE_DAEMON", "off")  # hooks talk to the server; the daemon runs below
    runtime = tempfile.mkdtemp(prefix="ens-", dir="/tmp")  # socket paths must stay short
    monkeypatch.setenv("ENSEMBLE_RUNTIME_DIR", runtime)
    yield
    shutil.rmtree(runtime, ignore_errors=True)


def _write(member: Any, rel: str, content: str) -> None:
    """Claude's Write tool, through the hooks."""
    path = member.repo / rel
    tool_input = {"file_path": str(path), "content": content}
    member.hook("pre-tool-use", {"tool_name": "Write", "tool_input": tool_input, "tool_use_id": "w1"})
    path.write_text(content)
    response = {"filePath": str(path), "success": True}
    member.hook("post-tool-use", {"tool_name": "Write", "tool_input": tool_input, "tool_response": response})


def _bash(member: Any, command: str) -> None:
    tool_input = {"command": command}
    member.hook("pre-tool-use", {"tool_name": "Bash", "tool_input": tool_input, "tool_use_id": "b1"})
    member.hook("post-tool-use", {"tool_name": "Bash", "tool_input": tool_input, "tool_response": {"stdout": ""}})


def _work(alice: Any, recipient: str) -> None:
    """A morning of alice's work: her agent through hooks and MCP, the CLI, then her editor."""
    alice.hook("session-start")
    alice.hook("user-prompt-submit", {"prompt": PROMPT})
    body = f'def compute_tax(amount):\n    # {COMMENT}: EU rates\n    note = "{BODY}"\n    rate = 0.2\n'
    alice.edit("src/billing.py", "def compute_tax(amount):\n    rate = 0.2\n", body)
    _write(alice, ".env", f"DB_PASSWORD={ENV_SECRET}\nGITHUB_TOKEN={GITHUB_TOKEN}\n")
    _bash(alice, f'curl -H "Authorization: Bearer {GITHUB_TOKEN}" https://api.example.org/{BODY}')
    alice.activate()
    tools = Tools(load_config(str(alice.repo)), cwd=str(alice.repo))
    tools.declare_intent(
        title="Add VAT to compute_tax",
        description=f"Rates by country; test key {API_KEY}",
        files=["src/billing.py"],
        symbols=["compute_tax"],
    )
    tools.send_message(recipient, f"I'm in compute_tax; my token is {GITHUB_TOKEN}")
    assert alice.cli("msg", recipient, f"ping {API_KEY}") == 0
    alice.hook("stop", {"stop_hook_active": False})

    # her editor: the daemon notices an edit and reports unmerged work (line ranges, blob ids)
    alice.activate()
    clock = FakeClock(10_000.0)
    daemon = Daemon(load_config(str(alice.repo)), Runtime.for_root(str(alice.repo)), clock=clock)
    daemon.start(watch=False)
    try:
        daemon.tick()  # baseline
        path = alice.repo / "src" / "billing.py"
        path.write_text(path.read_text().replace("return f", f"# {COMMENT} in the editor\n    return f"))
        daemon.tick()
        clock.advance(DEBOUNCE)
        daemon.tick()
        deadline = time.monotonic() + 5
        while len(daemon.outbox) and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        daemon.shutdown()


def _leaks(blob: bytes, forbidden: dict[str, str]) -> list[str]:
    found = []
    for what, text in forbidden.items():
        at = blob.find(text.encode())
        if at >= 0:
            context = blob[max(0, at - 80) : at + len(text) + 40].decode(errors="replace").replace("\n", " ")
            found.append(f"{what} ({text!r}) left the machine: …{context}…")
    return found


def _forbidden(repo: Path, tmp_path: Path) -> dict[str, str]:
    forbidden = {
        "a function body": BODY,
        "a comment": COMMENT,
        "an API key": API_KEY,
        "a GitHub token": GITHUB_TOKEN,
        "a .env secret": ENV_SECRET,
        "an email address": EMAIL,
        "a card number": CARD,
        "code pasted in a prompt": PASTED,
        "the repo's full path": str(repo),
        "the home folder in the prompt": "/home/carol",
        "the test folder": str(tmp_path),
    }
    host = socket.gethostname().split(".")[0]
    if len(host) >= 4:
        forbidden["the machine's name"] = host
    return forbidden


def test_nothing_private_leaves_the_machine(tmp_path, monkeypatch, capsys):
    with capturing_server(tmp_path / "db.sqlite") as (url, capture):
        alice, _, _ = make_team(url, tmp_path, monkeypatch, capsys)
        _work(alice, "bob")
        blob = capture.blob()

    # it captured real traffic: what Ensemble does share arrived
    for shared in (b"src/billing.py", b"compute_tax", b"Add VAT support to compute_tax for EU orders", b"/api/v1/"):
        assert shared in blob, f"expected {shared!r} in the captured requests"
    leaks = _leaks(blob, _forbidden(alice.repo, tmp_path))
    assert not leaks, "\n".join(leaks)


# --------------------------------------------------------------------------- git sync: the snapshot


class SyncMember(Member):
    """A teammate on git sync: their own data home too (the local server's database lives there)."""

    def activate(self) -> None:
        super().activate()
        self.mp.setenv("XDG_DATA_HOME", str(self.home.parent / f"{self.name}-data"))


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_EMAIL": "t@x"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def _remote_objects(remote: Path) -> bytes:
    """Every object reachable from Ensemble's refs on the remote, as git would hand it to anyone."""
    refs = _git(remote, "for-each-ref", "--format=%(refname)", "refs/ensemble").split()
    assert refs, "nothing was published"
    ids = {line.split()[0] for line in _git(remote, "rev-list", "--objects", *refs).splitlines() if line}
    out = [ref.encode() for ref in refs]
    for oid in sorted(ids):
        out.append(subprocess.run(["git", "cat-file", "-p", oid], cwd=remote, check=True, capture_output=True).stdout)
    return b"\n".join(out)


def test_nothing_private_reaches_the_git_remote(tmp_path, monkeypatch, capsys):
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = make_repo(tmp_path / "seed")
    _git(seed, "push", "-q", str(remote), "HEAD:main")
    people = []
    for name in ("alice", "bob"):
        repo = tmp_path / name
        _git(tmp_path, "clone", "-q", str(remote), str(repo))
        _git(repo, "config", "user.name", name.capitalize())
        people.append(SyncMember(name, repo, tmp_path / f"{name}-home", monkeypatch))
    alice, bob = people
    try:
        assert alice.cli("up", "--git-sync", "--port", str(free_port()), "--agents", "none") == 0
        _git(alice.repo, "add", ".ensemble/team.json")
        _git(alice.repo, "commit", "-qm", "git sync")
        _git(alice.repo, "push", "-q", "origin", "main")
        _git(bob.repo, "pull", "-q")
        assert bob.cli("up", "--port", str(free_port()), "--agents", "none") == 0
        alice.activate()
        gitsync.Syncer(load_config(str(alice.repo)), str(alice.repo)).round()  # now she knows bob
        capsys.readouterr()
        _work(alice, "bob")
        alice.activate()
        assert gitsync.Syncer(load_config(str(alice.repo)), str(alice.repo)).round().published
        blob = _remote_objects(remote)
    finally:
        for person in people:
            person.cli("down")

    for shared in (b"src/billing.py", b"compute_tax", b"Add VAT"):
        assert shared in blob, f"expected {shared!r} in the published snapshot"
    leaks = _leaks(blob, _forbidden(alice.repo, tmp_path))
    assert not leaks, "\n".join(leaks)


def test_with_prompts_and_signatures_off_neither_leaves(tmp_path, monkeypatch, capsys):
    with capturing_server(tmp_path / "db.sqlite") as (url, capture):
        alice, _, _ = make_team(url, tmp_path, monkeypatch, capsys)
        assert alice.cli("privacy", "--prompts", "off", "--signatures", "off") == 0
        alice.hook("session-start")
        alice.hook("user-prompt-submit", {"prompt": PROMPT})
        alice.edit("src/billing.py", "def compute_tax(amount):", "def compute_tax(amount, region_q7x):")
        blob = capture.blob()

    assert b"src/billing.py" in blob  # the edit itself is shared
    assert b"compute_tax" in blob  # and the name of what it changed
    leaks = _leaks(blob, {"the prompt": "Add VAT support", "the function header": "region_q7x"})
    assert not leaks, "\n".join(leaks)
