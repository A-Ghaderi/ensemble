"""What Windows needs, checked here: a cp1252 console, no fcntl, no Unix sockets, backslash paths."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types

from ensemble import locks
from ensemble.daemon import protocol
from ensemble.integrations.claude_code import installer

GREETING = "\u0633\u0644\u0627\u0645 caf\u00e9"  # Persian and an accent: not in cp1252's printable set


def test_the_cli_reads_and_writes_utf8_whatever_the_console_code_page():
    code = "from ensemble.cli import utf8_streams; utf8_streams(); import sys; print(sys.stdin.read(), '\u2713')"
    run = subprocess.run(
        [sys.executable, "-c", code], input=GREETING.encode(), capture_output=True, check=False,
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )  # fmt: skip
    assert run.returncode == 0, run.stderr.decode(errors="replace")
    assert run.stdout.decode("utf-8").strip() == f"{GREETING} \u2713"


def test_a_hook_given_utf8_on_a_cp1252_console_still_answers(tmp_path):
    payload = json.dumps({"session_id": "s", "cwd": str(tmp_path), "prompt": GREETING}, ensure_ascii=False)
    run = subprocess.run(
        [sys.executable, "-m", "ensemble", "hook", "user-prompt-submit"], input=payload.encode(),
        capture_output=True, check=False, cwd=tmp_path, env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )  # fmt: skip
    assert run.returncode == 0
    assert run.stderr == b""


def test_the_lock_is_exclusive_on_posix(tmp_path):
    path = tmp_path / "x.lock"
    first = os.open(path, os.O_RDWR | os.O_CREAT)
    second = os.open(path, os.O_RDWR)
    try:
        assert locks.try_lock(first)
        assert not locks.try_lock(second)
    finally:
        os.close(first)
    assert locks.try_lock(second)  # closing released it
    os.close(second)


def test_the_lock_uses_msvcrt_on_windows(tmp_path, monkeypatch):
    calls = []

    def locking(fd, mode, size):
        calls.append((mode, size))
        if len(calls) > 1:
            raise OSError("locked")

    monkeypatch.setitem(sys.modules, "msvcrt", types.SimpleNamespace(LK_NBLCK=2, locking=locking))
    monkeypatch.setattr(sys, "platform", "win32")
    fd = os.open(tmp_path / "x.lock", os.O_RDWR | os.O_CREAT)
    try:
        assert locks.try_lock(fd)
        assert not locks.try_lock(fd)
    finally:
        os.close(fd)
    assert calls == [(2, 1), (2, 1)]


def test_hook_commands_name_python_with_forward_slashes_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", "C:\\Program Files\\Python312\\python.exe")
    assert installer.hook_command("stop", "local") == '"C:/Program Files/Python312/python.exe" -m ensemble hook stop'


def test_without_unix_sockets_there_is_simply_no_daemon(monkeypatch):
    monkeypatch.delattr(protocol.socket, "AF_UNIX", raising=False)
    assert protocol.ask("/nowhere.sock", {"action": "ping"}) is None
