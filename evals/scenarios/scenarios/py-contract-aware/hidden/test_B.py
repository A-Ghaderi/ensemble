from datetime import datetime, timedelta, timezone

from planner.model import Task
from planner.schedule import schedule_in


def test_schedule_in():
    now = datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc)
    assert schedule_in(Task(1, "a"), "2h", now).due == now + timedelta(hours=2)
