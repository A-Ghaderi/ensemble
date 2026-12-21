from datetime import datetime

from planner.model import Task
from planner.schedule import snooze


def test_snooze():
    now = datetime(2026, 1, 10, 9, 0)
    assert snooze(Task(1, "a"), "2h", now).due == datetime(2026, 1, 10, 11, 0)
    assert snooze(Task(2, "b", due=datetime(2026, 1, 12)), "1d", now).due == datetime(2026, 1, 13)
