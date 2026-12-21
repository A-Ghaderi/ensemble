from datetime import datetime, timedelta, timezone

from planner.model import Task
from planner.schedule import schedule_in


def test_default_now_after_the_change():
    task = schedule_in(Task(1, "a"), "2h")
    assert task.due.tzinfo is not None
    assert abs(task.due - (datetime.now(timezone.utc) + timedelta(hours=2))) < timedelta(minutes=1)
