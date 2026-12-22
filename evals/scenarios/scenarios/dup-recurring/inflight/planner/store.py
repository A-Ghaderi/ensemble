"""Saving tasks to a JSON file."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from planner.model import Task


def save(tasks: list[Task], path: Path) -> None:
    rows = [
        {
            "id": t.id,
            "title": t.title,
            "due": t.due.isoformat() if t.due else None,
            "priority": t.priority,
            "done": t.done,
            "every": t.every,
        }
        for t in tasks
    ]
    path.write_text(json.dumps(rows, indent=2))


def load(path: Path) -> list[Task]:
    rows = json.loads(path.read_text())
    return [
        Task(
            r["id"],
            r["title"],
            datetime.fromisoformat(r["due"]) if r["due"] else None,
            r["priority"],
            r["done"],
            r.get("every"),
        )
        for r in rows
    ]


def get(tasks: list[Task], task_id: int) -> Task | None:
    """The task with this id, or ``None``."""
    return next((t for t in tasks if t.id == task_id), None)
