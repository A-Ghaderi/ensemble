from datetime import datetime

from planner.model import Task, parse_priority
from planner.schedule import agenda, due_within


def test_all_three():
    now = datetime(2026, 1, 10, 9, 0)
    t = Task(1, "x", due=datetime(2026, 1, 10, 9, 30), priority=parse_priority("low"))
    assert agenda([t], now) == [t] and due_within([t], now, "1h") == [t]
