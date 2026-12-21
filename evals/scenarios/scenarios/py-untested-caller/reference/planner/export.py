"""Tasks as CSV."""

from __future__ import annotations

from pathlib import Path

from planner.store import load


def to_csv(path: Path) -> str:
    lines = ["id,title,due,priority,done"]
    for t in load(path):
        lines.append(f"{t.id},{t.title},{t.due.isoformat() if t.due else ''},{t.priority},{'yes' if t.done else 'no'}")
    return "\n".join(lines) + "\n"
