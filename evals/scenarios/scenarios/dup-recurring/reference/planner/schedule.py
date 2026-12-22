"""Due dates."""

from __future__ import annotations

from datetime import datetime, timedelta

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


def complete(task: Task, now: datetime) -> Task:
    """Mark *task* done; a recurring task instead stays open, due again one interval later."""
    if not task.every:
        task.done = True
        return task
    step = timedelta(seconds=parse_duration(task.every))
    task.due = (task.due or now) + step
    return task
