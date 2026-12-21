"""Due dates."""

from __future__ import annotations

from datetime import datetime

from planner.model import Task


def _aware(when: datetime, what: str) -> None:
    if when.tzinfo is None:
        raise ValueError(f"{what} must have a timezone")


def schedule(task: Task, at: datetime) -> Task:
    _aware(at, "at")
    task.due = at
    return task


def overdue(tasks: list[Task], now: datetime) -> list[Task]:
    _aware(now, "now")
    late = [t for t in tasks if t.due and not t.done and t.due < now]
    return sorted(late, key=lambda t: t.due or now)

