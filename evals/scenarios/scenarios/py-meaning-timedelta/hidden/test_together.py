from datetime import datetime, timedelta

from planner.durations import parse_duration
from planner.model import Task
from planner.schedule import snooze


def test_both():
    assert parse_duration("30m") == timedelta(minutes=30)
    now = datetime(2026, 1, 10, 9, 0)
    assert snooze(Task(1, "a"), "30m", now).due == datetime(2026, 1, 10, 9, 30)
