"""What does Ensemble cost an agent? Context it adds, time its hooks take, and tokens on a real session.

Builds a small repo on a fresh local server, adds a pretend teammate with ``ensemble demo`` (so there is
something to report), then measures:

* text: the MCP tool list and instructions, and what each Claude Code hook adds to the context
  (SessionStart briefing, UserPromptSubmit, a PreToolUse warning, PostToolUse notifications);
* latency: wall time of each hook as Claude Code runs it (a new process), with and without the daemon;
* tokens (``--claude``): one-turn ``claude -p`` sessions in the same repo with and without Ensemble,
  read from Claude Code's own usage report.

Nothing outside ``--root`` is touched: the run has its own XDG config and data folders.

    python evals/overhead/measure.py --root DIR [--claude] [--runs 3]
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
import time
from pathlib import Path
from typing import Any, ClassVar

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
VENV_BIN = REPO / ".venv" / "bin"
ENSEMBLE = VENV_BIN / "ensemble"
CLAUDE = os.environ.get("TRIAL_CLAUDE") or shutil.which("claude") or "claude"
MODEL = os.environ.get("TRIAL_MODEL", "claude-sonnet-5-5")
GIT = {
    "GIT_AUTHOR_NAME": "dev",
    "GIT_AUTHOR_EMAIL": "dev@x.invalid",
    "GIT_COMMITTER_NAME": "dev",
    "GIT_COMMITTER_EMAIL": "dev@x.invalid",
}

CART = '''"""Shopping cart totals."""


def total(items):
    subtotal = sum(i.price * i.qty for i in items)
    tax = subtotal * 0.2
    return subtotal + tax


def discount(items, code):
    if code == "TEN":
        return total(items) * 0.9
    return total(items)
'''
PROMPT = "Reply with just OK."


def tokens(chars: int) -> int:
    """A rough token count for English and code (about 4 characters a token)."""
    return round(chars / 4)


class Run:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = root / "shop"
        self.plain = root / "shop-plain"

    def env(self, **extra: str) -> dict[str, str]:
        keep = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TMPDIR")
        env = {k: v for k, v in os.environ.items() if k in keep}
        env.update(
            XDG_CONFIG_HOME=str(self.root / "config"),
            XDG_DATA_HOME=str(self.root / "data"),
            XDG_CACHE_HOME=str(self.root / "cache"),
            NO_COLOR="1",
            PATH=f"{VENV_BIN}:/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin",
            **GIT,
        )
        env.update(extra)
        return env

    def sh(self, args: list[str], cwd: Path, **kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            check=kw.pop("check", False),
            cwd=cwd,
            env=kw.pop("env", None) or self.env(),
            text=True,
            capture_output=True,
            **kw,
        )

    # ---- setup ---------------------------------------------------------------------------------
    def setup(self) -> None:
        for repo in (self.repo, self.plain):
            (repo / "shop").mkdir(parents=True)
            (repo / "shop" / "cart.py").write_text(CART)
            (repo / "README.md").write_text("# shop\n\nA tiny shop.\n")
            self.sh(["git", "init", "-q"], repo, check=True)
            self.sh(["git", "add", "-A"], repo, check=True)
            self.sh(["git", "commit", "-qm", "init"], repo, check=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        up = self.sh([str(ENSEMBLE), "up", "--port", str(port), "--agents", "none", "--as", "dev"], self.repo)
        if up.returncode:
            raise SystemExit(f"ensemble up failed:\n{up.stdout}\n{up.stderr}")
        demo = self.sh([str(ENSEMBLE), "demo", "--file", "shop/cart.py"], self.repo)
        if demo.returncode:
            raise SystemExit(f"ensemble demo failed:\n{demo.stdout}\n{demo.stderr}")

    def hook_command(self) -> list[str]:
        """The command Claude Code runs for a hook, from the settings `up` wrote."""
        for name in ("settings.local.json", "settings.json"):
            path = self.repo / ".claude" / name
            if path.exists():
                hooks = json.loads(path.read_text()).get("hooks", {})
                for entries in hooks.values():
                    for entry in entries:
                        for h in entry.get("hooks", []):
                            cmd = str(h.get("command", ""))
                            if "ensemble" in cmd and "hook" in cmd:
                                return ["/bin/sh", "-c", cmd.rsplit(" hook ", 1)[0] + ' hook "$0"']
        raise SystemExit("no Ensemble hook found in .claude/")

    # ---- text -----------------------------------------------------------------------------------
    def hook(self, event: str, payload: dict[str, Any], **env: str) -> tuple[float, str]:
        """Run one hook as Claude Code does; returns (seconds, context it adds)."""
        body = {"session_id": "measure-1", "cwd": str(self.repo), "transcript_path": "", **payload}
        start = time.perf_counter()
        res = self.sh([*self.hook_command(), event], self.repo, input=json.dumps(body), env=self.env(**env))
        took = time.perf_counter() - start
        out = res.stdout.strip()
        if not out:
            return took, ""
        try:
            data = json.loads(out)
        except ValueError:
            return took, out  # plain text output is added as context too
        spec = data.get("hookSpecificOutput") or {}
        return took, str(spec.get("additionalContext") or data.get("systemMessage") or "")

    PAYLOADS: ClassVar[dict[str, dict[str, Any]]] = {
        "session-start": {"hook_event_name": "SessionStart", "source": "startup"},
        "user-prompt-submit": {"hook_event_name": "UserPromptSubmit", "prompt": "make the tax rate configurable"},
        "pre-tool-use": {
            "hook_event_name": "PreToolUse",
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "shop/cart.py",
                "old_string": "    tax = subtotal * 0.2",
                "new_string": "    tax = subtotal * rate",
            },
        },
        "post-tool-use": {
            "hook_event_name": "PostToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": "README.md"},
            "tool_response": {},
        },
    }

    def texts(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for event in ("session-start", "user-prompt-submit", "pre-tool-use"):
            payload = dict(self.PAYLOADS[event])
            if event == "pre-tool-use":
                payload["tool_input"] = {**payload["tool_input"], "file_path": str(self.repo / "shop" / "cart.py")}
            out[event] = self.hook(event, payload)[1]
        # A message from the teammate shows what PostToolUse delivers between tool calls.
        self.teammate_says("I'm changing how tax is computed in shop/cart.py, ping me before touching total().")
        time.sleep(1.5)  # the daemon pushes it to the local inbox
        out["post-tool-use"] = self.hook("post-tool-use", self.PAYLOADS["post-tool-use"])[1]
        out.update(self.mcp_text())
        return out

    def teammate_says(self, text: str) -> None:
        os.environ.update(XDG_CONFIG_HOME=str(self.root / "config"), XDG_DATA_HOME=str(self.root / "data"))
        from ensemble.client import Client, load_config  # noqa: PLC0415

        cfg = load_config(str(self.repo))
        state = json.loads((self.root / "data" / "ensemble" / "demo.json").read_text())
        Client(cfg.server, cfg.project_id, state[cfg.project_id]["token"]).send_message("dev", text)

    def mcp_text(self) -> dict[str, str]:
        import mcp  # noqa: PLC0415

        spec = json.loads((self.repo / ".mcp.json").read_text())["mcpServers"]["ensemble"]
        params = mcp.StdioServerParameters(
            command=spec["command"], args=spec.get("args", []), cwd=str(self.repo), env=self.env()
        )

        async def run() -> tuple[str, str]:
            async with mcp.Client(params, read_timeout_seconds=30) as c:
                tools = (await c.list_tools()).tools
                listed = [t.model_dump(exclude_none=True, by_alias=True) for t in tools]
                return json.dumps(listed, separators=(",", ":")), c.instructions or ""

        tools, instructions = asyncio.run(asyncio.wait_for(run(), 60))
        return {"mcp tool list": tools, "mcp instructions": instructions}

    # ---- latency --------------------------------------------------------------------------------
    def latency(self, runs: int) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        python = str(VENV_BIN / "python")
        times = [self._time([python, "-c", "pass"]) for _ in range(runs)]
        out["python start (baseline)"] = summary(times)
        for daemon in ("on", "off"):
            for event in ("post-tool-use", "pre-tool-use", "user-prompt-submit"):
                payload = dict(self.PAYLOADS[event])
                if event == "pre-tool-use":
                    payload["tool_input"] = {**payload["tool_input"], "file_path": str(self.repo / "shop" / "cart.py")}
                extra = {} if daemon == "on" else {"ENSEMBLE_DAEMON": "off"}
                if daemon == "off":
                    self.sh([str(ENSEMBLE), "daemon", "stop"], self.repo)
                self.hook(event, payload, **extra)  # warm up
                out[f"{event}, daemon {daemon}"] = summary([self.hook(event, payload, **extra)[0] for _ in range(runs)])
        return out

    def _time(self, args: list[str]) -> float:
        start = time.perf_counter()
        self.sh(args, self.repo)
        return time.perf_counter() - start

    # ---- tokens ---------------------------------------------------------------------------------
    def claude(self, cwd: Path) -> dict[str, Any]:
        res = self.sh(
            [
                CLAUDE,
                "-p",
                PROMPT,
                "--model",
                MODEL,
                "--output-format",
                "json",
                "--setting-sources",
                "project,local",
                "--no-session-persistence",
                "--max-budget-usd",
                "0.5",
            ],
            cwd,
            env=self.env(),
            timeout=300,
        )
        data = json.loads(res.stdout.strip().splitlines()[-1])
        usage = data.get("usage") or {}
        return {
            "input": usage.get("input_tokens", 0)
            + usage.get("cache_creation_input_tokens", 0)
            + usage.get("cache_read_input_tokens", 0),
            "output": usage.get("output_tokens", 0),
            "cost_usd": data.get("total_cost_usd", 0.0),
            "seconds": data.get("duration_ms", 0) / 1000,
        }

    def sessions(self, runs: int) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {"without Ensemble": [], "with Ensemble": []}
        for _ in range(runs):
            out["without Ensemble"].append(self.claude(self.plain))
            out["with Ensemble"].append(self.claude(self.repo))
        return out

    def cleanup(self) -> None:
        self.sh([str(ENSEMBLE), "demo", "--stop"], self.repo)
        self.sh([str(ENSEMBLE), "daemon", "stop"], self.repo)
        self.sh([str(ENSEMBLE), "down"], self.repo)


def summary(seconds: list[float]) -> dict[str, float]:
    ms = sorted(s * 1000 for s in seconds)
    return {"median_ms": round(statistics.median(ms)), "p90_ms": round(ms[min(len(ms) - 1, int(len(ms) * 0.9))])}


def report(texts: dict[str, str], lat: dict[str, dict[str, float]], runs: dict[str, list[dict[str, Any]]]) -> str:
    lines = ["## Context added", "", "| What | When | Characters | ~Tokens |", "|---|---|---:|---:|"]
    when = {
        "mcp tool list": "every request (unless Claude Code defers MCP tools)",
        "mcp instructions": "every request",
        "session-start": "once, at session start",
        "user-prompt-submit": "each prompt, only when there is news",
        "pre-tool-use": "before an edit, only on a conflict",
        "post-tool-use": "after a tool call, only when there is news",
    }
    for name, text in texts.items():
        lines.append(f"| {name} | {when.get(name, '')} | {len(text):,} | {tokens(len(text)):,} |")
    lines += ["", "## Hook latency (new process each time, as Claude Code runs them)", ""]
    lines += ["| Hook | Median ms | p90 ms |", "|---|---:|---:|"]
    for name, s in lat.items():
        lines.append(f"| {name} | {s['median_ms']} | {s['p90_ms']} |")
    if runs:
        lines += ["", f"## One-turn session (`claude -p`, {MODEL})", ""]
        lines += ["| Setup | Input tokens | Output tokens | Cost USD | Seconds |", "|---|---:|---:|---:|---:|"]
        for name, rs in runs.items():
            if rs:
                med = {k: statistics.median(r[k] for r in rs) for k in rs[0]}
                lines.append(
                    f"| {name} | {med['input']:,.0f} | {med['output']:,.0f} | {med['cost_usd']:.4f} | "
                    f"{med['seconds']:.1f} |"
                )
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, required=True, help="an empty scratch folder")
    ap.add_argument("--runs", type=int, default=15, help="hook runs per measurement")
    ap.add_argument("--claude", action="store_true", help="also run real Claude Code sessions (costs a few cents)")
    ap.add_argument("--claude-runs", type=int, default=3)
    ap.add_argument("--out", type=Path, help="write the JSON results here")
    args = ap.parse_args()
    root = args.root.resolve()
    if root.exists() and any(root.iterdir()):
        raise SystemExit(f"{root} is not empty")
    root.mkdir(parents=True, exist_ok=True)
    run = Run(root)
    try:
        run.setup()
        texts = run.texts()
        sessions = run.sessions(args.claude_runs) if args.claude else {}
        lat = run.latency(args.runs)
    finally:
        run.cleanup()
    print(report(texts, lat, sessions))
    if args.out:
        args.out.write_text(
            json.dumps({"model": MODEL, "texts": texts, "latency": lat, "sessions": sessions}, indent=2) + "\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
