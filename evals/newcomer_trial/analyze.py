"""Summarize newcomer-trial sessions: outcome, effort, failed commands and each agent's FRICTION list.

python evals/newcomer_trial/analyze.py --root DIR
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


def _events(path: Path) -> list[dict[str, Any]]:
    out = []
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def summarize(run: Path) -> dict[str, Any]:
    meta = json.loads((run / "meta.json").read_text())
    events = _events(run / "transcript.jsonl") if (run / "transcript.jsonl").exists() else []
    commands: dict[str, str] = {}
    failed: list[str] = []
    for ev in events:
        msg = ev.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if block.get("type") == "tool_use" and block.get("name") == "Bash":
                commands[block["id"]] = block["input"].get("command", "")
            elif block.get("type") == "tool_result" and block.get("is_error"):
                cmd = commands.get(block.get("tool_use_id", ""), "")
                if cmd:
                    text = block.get("content")
                    text = text if isinstance(text, str) else json.dumps(text)
                    failed.append(f"{cmd[:100]}  →  {text.strip().splitlines()[-1][:160] if text.strip() else ''}")
    final = next((ev for ev in reversed(events) if ev.get("type") == "result"), {})
    result = str(final.get("result", ""))
    friction = result.split("FRICTION:", 1)[1].strip() if "FRICTION:" in result else "(no FRICTION section)"
    ensemble_cmds = [c for c in commands.values() if re.search(r"(^|[/\s])ensemble\s", c)]
    return {
        "name": run.name,
        "pass": bool(meta.get("checks")) and all(meta["checks"].values()),
        "invalid": bool(meta.get("usage_limited")),
        "checks": meta.get("checks"),
        "seconds": meta.get("seconds"),
        "cost_usd": final.get("total_cost_usd"),
        "turns": final.get("num_turns"),
        "bash_commands": len(commands),
        "ensemble_commands": len(ensemble_cmds),
        "failed_commands": failed,
        "friction": friction,
        "probes": meta.get("probes"),
        "doctor": meta.get("doctor"),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--json", type=Path, help="also write all summaries here")
    a = ap.parse_args()
    runs = sorted(p for p in (a.root / "runs").iterdir() if (p / "meta.json").exists())
    rows = [summarize(r) for r in runs]
    print("| session | result | minutes | cost $ | turns | commands | failed |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        result = "INVALID" if r["invalid"] else "PASS" if r["pass"] else "FAIL"
        cells = [r["name"], result, f"{(r['seconds'] or 0) / 60:.1f}", f"{r['cost_usd'] or 0:.2f}", r["turns"]]
        cells += [r["bash_commands"], len(r["failed_commands"])]
        print("| " + " | ".join(str(c) for c in cells) + " |")
    for r in rows:
        print(f"\n## {r['name']}: {r['checks']}")
        for f in r["failed_commands"]:
            print(f"  ✗ {f}")
        print("  FRICTION:", r["friction"][:1500].replace("\n", "\n    "))
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
