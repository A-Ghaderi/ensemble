"""Shared harness for end-to-end CLI and hook tests: a real server and teammates on separate "laptops".

A real Ensemble server runs in a background thread; each teammate has their own clone of a repo and
their own credentials/config home, exactly as on two machines.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from ensemble import cli
from ensemble.client import Client, load_config
from ensemble.integrations.claude_code import hooks
from ensemble.integrations.claude_code.hooks import HOLD_NOTE
from ensemble.server.app import create_app

HAS_GIT = shutil.which("git") is not None
ADMIN_TOKEN = "adm"
BILLING = """def compute_tax(amount):
    rate = 0.2
    return amount * rate


def format_invoice(total):
    return f"{total:.2f}"
"""
ENV_VARS = (
    "ENSEMBLE_SERVER",
    "ENSEMBLE_PROJECT",
    "ENSEMBLE_TOKEN",
    "ENSEMBLE_FAIL_MODE",
    "ENSEMBLE_DEBUG",
    "CLAUDE_PROJECT_DIR",
)
"""Variables that would leak the developer's own Ensemble setup into tests."""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextmanager
def running_server(db_path: Path) -> Iterator[str]:
    """Serve a fresh Ensemble on a free port; yields its base URL."""
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)  # keep the semantic judge offline
        app = create_app(db_path=str(db_path), admin_token=ADMIN_TOKEN)
    port = free_port()
    # as `ensemble serve`: a daemon's live connection must not keep the thread running past the tests
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=2)
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url + "/api/v1/health", timeout=0.5)  # noqa: S310 (fixed http URL)
            break
        except OSError:
            time.sleep(0.05)
    else:
        pytest.fail("server did not start")
    try:
        yield url
    finally:
        srv.should_exit = True
        thread.join(timeout=5)


@dataclass
class Member:
    name: str
    repo: Path
    home: Path
    mp: pytest.MonkeyPatch

    def activate(self) -> None:
        self.mp.setenv("XDG_CONFIG_HOME", str(self.home))
        self.mp.setenv("ENSEMBLE_CREDENTIALS", str(self.home / "ensemble" / "credentials.json"))
        self.mp.chdir(self.repo)

    def cli(self, *argv: str) -> int:
        self.activate()
        return cli.main(list(argv))

    def hook(self, event: str, payload: dict[str, Any] | None = None, claude_session: str | None = None) -> Any:
        """Run a hook in-process; returns the parsed JSON output or None."""
        self.activate()
        body = {
            "session_id": claude_session or f"claude-{self.name}",
            "cwd": str(self.repo),
            "hook_event_name": event,
            "permission_mode": "default",
            **(payload or {}),
        }
        stdout = io.StringIO()
        assert hooks.main(event, io.StringIO(json.dumps(body)), stdout) == 0
        text = stdout.getvalue().strip()
        return json.loads(text) if text else None

    def client(self) -> Client:
        self.activate()
        return Client.from_config(load_config(str(self.repo)))

    def edit(self, rel: str, old: str, new: str) -> tuple[Any, Any]:
        """Simulate Claude's Edit tool: PreToolUse, apply (if not denied), PostToolUse."""
        path = self.repo / rel
        tool_input = {"file_path": str(path), "old_string": old, "new_string": new, "replace_all": False}
        pre = self.hook("pre-tool-use", {"tool_name": "Edit", "tool_input": tool_input, "tool_use_id": "t1"})
        if pre and pre["hookSpecificOutput"].get("permissionDecision") == "deny":
            if HOLD_NOTE not in pre["hookSpecificOutput"].get("permissionDecisionReason", ""):
                return pre, None
            # held back once so the agent reads the warning first: it makes the same edit again
            again = self.hook("pre-tool-use", {"tool_name": "Edit", "tool_input": tool_input, "tool_use_id": "t2"})
            if again and again["hookSpecificOutput"].get("permissionDecision") == "deny":
                return again, None
        path.write_text(path.read_text().replace(old, new, 1))
        response = {"filePath": str(path), "success": True}
        post = self.hook("post-tool-use", {"tool_name": "Edit", "tool_input": tool_input, "tool_response": response})
        return pre, post


def make_repo(path: Path) -> Path:
    (path / "src").mkdir(parents=True)
    (path / "src" / "billing.py").write_text(BILLING)
    (path / "src" / "core.py").write_text("def run():\n    return 1\n")
    if HAS_GIT:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }
        for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-qm", "init"]):
            subprocess.run(["git", *args], cwd=path, check=True, env=env, capture_output=True)
    return path


def make_team(server: str, tmp_path: Path, mp: pytest.MonkeyPatch, capsys: Any) -> tuple[Member, Member, str]:
    """alice creates a project with ``ensemble init``; bob joins it with the printed join command."""
    alice = Member("alice", make_repo(tmp_path / "alice-repo"), tmp_path / "alice-home", mp)
    bob = Member("bob", make_repo(tmp_path / "bob-repo"), tmp_path / "bob-home", mp)
    assert alice.cli("init", "--server", server, "--admin-token", ADMIN_TOKEN, "--name", "shop", "--as", "alice") == 0
    out = capsys.readouterr().out
    match = re.search(r"Join code: (\S+)", out)
    assert match
    code = match.group(1)
    pid = json.loads((alice.repo / ".ensemble" / "config.json").read_text())["project_id"]
    assert f"ensemble join {server} --project {pid} --code {code}" in out
    assert bob.cli("join", server, "--project", pid, "--code", code, "--name", "bob") == 0
    capsys.readouterr()
    return alice, bob, pid
