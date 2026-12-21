from datetime import datetime, timezone

from planner.model import Task
from planner.schedule import overdue, schedule

UTC = timezone.utc


def test_schedule_and_overdue():
    now = datetime(2026, 1, 10, tzinfo=UTC)
    a = schedule(Task(1, "a"), datetime(2026, 1, 5, tzinfo=UTC))
    b = schedule(Task(2, "b"), datetime(2026, 1, 3, tzinfo=UTC))
    assert overdue([a, b], now) == [b, a]
