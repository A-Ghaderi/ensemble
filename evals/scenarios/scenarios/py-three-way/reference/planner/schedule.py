"""Due dates."""

from __future__ import annotations

from datetime import datetime

from datetime import timedelta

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


def agenda(tasks: list[Task], now: datetime) -> list[Task]:
    late = overdue(tasks, now)
    rest = [t for t in tasks if not t.done and t not in late]
    rest.sort(key=lambda t: (t.priority, t.due is None, t.due or now))
    return late + rest


def due_within(tasks: list[Task], now: datetime, text: str) -> list[Task]:
    end = now + timedelta(seconds=parse_duration(text))
    soon = [t for t in tasks if t.due and not t.done and now <= t.due <= end]
    return sorted(soon, key=lambda t: t.due or now)
