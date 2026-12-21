from datetime import datetime

from planner.model import Task
from planner.schedule import overdue, schedule


def test_schedule_and_overdue():
    now = datetime(2026, 1, 10)
    a = schedule(Task(1, "a"), datetime(2026, 1, 5))
    b = schedule(Task(2, "b"), datetime(2026, 1, 3))
    c = schedule(Task(3, "c"), datetime(2026, 1, 20))
    d = schedule(Task(4, "d", done=True), datetime(2026, 1, 1))
    assert overdue([a, b, c, d], now) == [b, a]
