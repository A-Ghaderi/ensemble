"""Due dates."""

from __future__ import annotations

from datetime import datetime

from planner.durations import parse_duration
from planner.model import Task


def schedule(task: Task, at: datetime) -> Task:
    """Set the task's due date."""
    task.due = at
    return task


def overdue(tasks: list[Task], now: datetime) -> list[Task]:
    """Open tasks whose due date has passed, earliest first."""
    late = [t for t in tasks if t.due and not t.done and t.due < now]
    return sorted(late, key=lambda t: t.due or now)


def snooze(task: Task, text: str, now: datetime) -> Task:
    task.due = (task.due or now) + parse_duration(text)
    return task
