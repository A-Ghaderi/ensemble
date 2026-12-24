"""Measure live mode: what hooks cost an agent, and how fast a teammate's work reaches it.

Runs a real server and real processes: each hook is ``python -m ensemble hook <event>`` exactly as
Claude Code starts it, and bob's daemon is a real detached ``ensemble daemon`` process.

* **Hook latency** (median / p95 over many runs) for the quick path (a tool that edits nothing), the
  edit path, and prompt submission, with the daemon running and with it switched off.
* **Propagation**: from alice's action to the moment bob's agent can see it:
  a message (server push to bob's daemon), and a merge risk created by alice editing a file in her
  *editor* (no hooks: her daemon's watcher notices, reports, the server predicts, bob's daemon hears).

    python scripts/eval_live.py [--runs 40]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import uvicorn

from ensemble.client import ApiError, Client
from ensemble.client.config import cred_key
from ensemble.daemon import control, protocol
from ensemble.daemon.runtime import Runtime
from ensemble.integrations.claude_code.sessions import SessionCache
from ensemble.server.app import create_app

ADMIN = "eval-admin"
CODE = "def compute_tax(amount):\n    rate = 0.2\n    return amount * rate\n\n\ndef total(x):\n    return x\n"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "e",
    "GIT_AUTHOR_EMAIL": "e@e",
    "GIT_COMMITTER_NAME": "e",
    "GIT_COMMITTER_EMAIL": "e@e",
    "GIT_CONFIG_GLOBAL": os.devnull,
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Laptop:
    """One teammate's machine: a clone, a config home, and the environment their tools run with."""

    def __init__(self, name: str, base: Path, origin: Path, server: str, project_id: str, token: str, rt: str):
        self.name = name
        self.repo = base / f"{name}-repo"
        self.home = base / f"{name}-home"
        subprocess.run(["git", "clone", "-q", str(origin), str(self.repo)], check=True, env={**os.environ, **GIT_ENV})
        (self.repo / ".ensemble").mkdir()
        (self.repo / ".ensemble" / "config.json").write_text(json.dumps({"server": server, "project_id": project_id}))
        (self.repo / ".git" / "info" / "exclude").write_text(".ensemble/\n")
        creds = self.home / "ensemble" / "credentials.json"
        creds.parent.mkdir(parents=True)
        creds.write_text(json.dumps({cred_key(server, project_id): {"token": token, "member": name, "prefs": {}}}))
        self.env = {
            **os.environ,
            **GIT_ENV,
            "XDG_CONFIG_HOME": str(self.home),
            "ENSEMBLE_CREDENTIALS": str(creds),
            "ENSEMBLE_RUNTIME_DIR": rt,
            "ENSEMBLE_SEMANTIC": "off",
        }
        self.runtime = Runtime.for_root(str(self.repo))
        self.client = Client(server, project_id, token)

    def hook(self, event: str, payload: dict[str, Any], daemon: bool = True) -> tuple[float, str]:
        body = {"session_id": f"claude-{self.name}", "cwd": str(self.repo), **payload}
        env = {**self.env, "ENSEMBLE_DAEMON": "on" if daemon else "off"}
        started = time.perf_counter()
        result = subprocess.run(
            [sys.executable, "-m", "ensemble", "hook", event],
            input=json.dumps(body),
            capture_output=True,
            text=True,
            env=env,
            cwd=self.repo,
            check=True,
        )
        return (time.perf_counter() - started) * 1000, result.stdout

    def start_daemon(self) -> None:
        subprocess.Popen(  # the same command control.spawn runs, with this laptop's environment
            [sys.executable, "-m", "ensemble", "daemon", "run", "--root", str(self.repo)],
            cwd=self.repo,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        wait(lambda: (self.ask("status") or {}).get("inbox_live"), 10, f"{self.name}'s daemon")

    def ask(self, op: str, **extra: Any) -> protocol.Message | None:
        return protocol.ask(self.runtime.socket_path, {"op": op, **extra})

    def session_id(self) -> str:
        from ensemble.client.config import load_config  # noqa: PLC0415

        os.environ["XDG_CONFIG_HOME"] = self.env["XDG_CONFIG_HOME"]
        os.environ["ENSEMBLE_CREDENTIALS"] = self.env["ENSEMBLE_CREDENTIALS"]
        sid = SessionCache(load_config(str(self.repo)), f"claude-{self.name}").load()
        if not sid:
            raise SystemExit("bob has no registered session")
        return sid


def wait(condition: Callable[[], Any], timeout: float, what: str, every: float = 0.002) -> float:
    """Poll *condition*; *every* 50 ms or slower when it asks the server (30 requests a second per member)."""
    started = time.perf_counter()
    while not condition():
        if time.perf_counter() - started > timeout:
            raise SystemExit(f"timed out waiting for {what}")
        time.sleep(every)
    return time.perf_counter() - started


def summary(samples: list[float]) -> str:
    ordered = sorted(samples)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return f"median {statistics.median(ordered):7.1f} ms   p95 {p95:7.1f} ms   (n={len(ordered)})"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=40)
    parser.add_argument(
        "--rtt", type=float, default=0.0, metavar="MS", help="simulated network round trip per API request"
    )
    args = parser.parse_args()
    if sys.platform == "win32" or shutil.which("git") is None:
        print("needs a Unix system with git")
        return 2
    base = Path(tempfile.mkdtemp(prefix="ensemble-live-"))
    rt = tempfile.mkdtemp(prefix="ens-", dir="/tmp")  # short: Unix socket paths are limited
    os.environ["ENSEMBLE_RUNTIME_DIR"] = rt  # where this process looks for the daemons' sockets
    app = Delayed(create_app(db_path=str(base / "ensemble.db"), admin_token=ADMIN), args.rtt / 1000)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    if args.rtt:
        print(f"Simulated network round trip: {args.rtt:.0f} ms per API request")
    threading.Thread(target=server.run, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    wait(lambda: _healthy(url), 10, "server", every=0.05)
    laptops: list[Laptop] = []
    try:
        origin = base / "origin"
        origin.mkdir()
        for git_args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-qm", "init"]):
            if git_args[0] == "add":
                (origin / "billing.py").write_text(CODE)
            subprocess.run(["git", *git_args], cwd=origin, check=True, env={**os.environ, **GIT_ENV})
        project = Client(url).create_project(ADMIN, "eval", admin_name="alice")
        pid = project["project"]["id"]
        bob_token = Client(url).join(pid, project["join_code"], "bob")["token"]
        alice = Laptop("alice", base, origin, url, pid, project["admin_token"], rt)
        bob = Laptop("bob", base, origin, url, pid, bob_token, rt)
        laptops = [alice, bob]
        for laptop in laptops:
            laptop.hook("session-start", {}, daemon=False)
        bare = _time(lambda: subprocess.run([sys.executable, "-c", "pass"], check=True))
        print(f"Python start-up alone: {summary(bare)}")

        print("\nHook latency, as Claude Code sees it (process start to exit)")
        quick = {"tool_name": "Read", "tool_input": {"file_path": "billing.py"}}
        edit_input = {"file_path": str(bob.repo / "billing.py"), "old_string": "x", "new_string": "x"}
        edit = {"tool_name": "Edit", "tool_input": edit_input, "tool_response": {"success": True}}
        prompt = {"prompt": "continue with the invoice totals please"}
        rows: list[tuple[str, list[float]]] = []
        for daemon in (False, True):
            if daemon:
                bob.start_daemon()
            label = "daemon" if daemon else "no daemon"
            rows.append(
                (
                    f"PostToolUse, Read  ({label})",
                    [bob.hook("post-tool-use", quick, daemon)[0] for _ in range(args.runs)],
                )
            )
            rows.append(
                (
                    f"PostToolUse, Edit  ({label})",
                    [bob.hook("post-tool-use", edit, daemon)[0] for _ in range(args.runs)],
                )
            )
            rows.append(
                (
                    f"UserPromptSubmit   ({label})",
                    [bob.hook("user-prompt-submit", prompt, daemon)[0] for _ in range(args.runs)],
                )
            )
        for label, samples in rows:
            print(f"  {label:<32} {summary(samples)}")

        print("\nPropagation: alice acts → bob's agent can see it")
        session = bob.session_id()
        delays = []
        for i in range(args.runs):
            while True:  # the server allows 10 messages at once, then 30 a minute: wait out the limit
                started = time.perf_counter()
                try:
                    alice.client.send_message("bob", f"ping {i}")
                    break
                except ApiError as error:
                    if error.status != 429:
                        raise
                    time.sleep(2.1)
            wait(lambda: (bob.ask("status") or {}).get("pending", 0) >= 1, 5, "message")
            delays.append((time.perf_counter() - started) * 1000)
            bob.ask("updates", session=session)  # bob's agent picks it up
        print(f"  message → bob's daemon                 {summary(delays)}")
        _, out = bob.hook("post-tool-use", quick)
        print(
            f"  (bob's next tool call injects pending updates: {'yes' if 'Team updates' in out or not out else 'no'})"
        )

        alice.start_daemon()
        (bob.repo / "billing.py").write_text(CODE.replace("rate = 0.2", "rate = 0.19"))
        wait(
            lambda: (bob.ask("status") or {}).get("outbox") == 0 and _reported(bob),
            15,
            "bob's workspace report",
            every=0.1,
        )
        started = time.perf_counter()
        (alice.repo / "billing.py").write_text(CODE.replace("rate = 0.2", "rate = 0.21"))  # in her editor
        took = wait(lambda: (bob.ask("status") or {}).get("urgent", 0) >= 1, 30, "urgent note at bob")
        print(f"  editor save → urgent merge-risk note at bob  {took * 1000:7.0f} ms")
        print("    (alice's watcher polls every 1 s while active, 3 s when idle; then report, predict, push)")
        wait(lambda: (bob.ask("status") or {}).get("high_risks", 0) >= 1, 5, "the risk on bob's status line")
        print(f"  bob's status line: {(bob.ask('status') or {}).get('text')}")
        for note in (bob.ask("updates", session=session, min_severity="high") or {}).get("notes", []):
            print(f"    urgent for bob: [{note['kind']}] {note['title']}: {note['body'][:110]}")
        return 0
    finally:
        for laptop in laptops:
            control.stop(laptop.runtime)
        server.should_exit = True
        shutil.rmtree(base, ignore_errors=True)
        shutil.rmtree(rt, ignore_errors=True)


class Delayed:
    """ASGI wrapper adding a fixed delay to each API request, like a server across a network."""

    def __init__(self, app: Any, seconds: float) -> None:
        self.app = app
        self.seconds = seconds

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if self.seconds and scope["type"] == "http":
            await asyncio.sleep(self.seconds)
        await self.app(scope, receive, send)


def _reported(laptop: Laptop) -> bool:
    # by member: folders reach the server only as salted hashes
    return any(w["member_name"] == laptop.name and w["files"] for w in laptop.client.workspaces())


def _healthy(url: str) -> bool:
    try:
        Client(url).health()
        return True
    except Exception:
        return False


def _time(fn: Callable[[], Any], runs: int = 20) -> list[float]:
    samples = []
    for _ in range(runs):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000)
    return samples


if __name__ == "__main__":
    raise SystemExit(main())
