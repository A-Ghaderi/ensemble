from datetime import datetime

from planner.model import Task
from planner.schedule import due_within


def test_due_within():
    now = datetime(2026, 1, 10, 9, 0)
    a = Task(1, "a", due=datetime(2026, 1, 10, 10, 30))
    b = Task(2, "b", due=datetime(2026, 1, 10, 9, 30))
    c = Task(3, "c", due=datetime(2026, 1, 10, 12, 0))
    d = Task(4, "d", due=datetime(2026, 1, 10, 9, 45), done=True)
    e = Task(5, "e", due=datetime(2026, 1, 10, 8, 0))
    assert due_within([a, b, c, d, e], now, "2h") == [b, a]
