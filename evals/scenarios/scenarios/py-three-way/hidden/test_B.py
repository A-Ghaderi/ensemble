from datetime import datetime

from planner.model import Task
from planner.schedule import agenda


def test_agenda():
    now = datetime(2026, 1, 10)
    late = Task(1, "late", due=datetime(2026, 1, 9), priority=3)
    later = Task(2, "later", due=datetime(2026, 1, 8), priority=3)
    urgent = Task(3, "urgent", due=datetime(2026, 1, 20), priority=1)
    urgent_undated = Task(4, "urgent-undated", priority=1)
    normal = Task(5, "normal", due=datetime(2026, 1, 15))
    done = Task(6, "done", due=datetime(2026, 1, 1), done=True)
    got = agenda([normal, urgent_undated, done, late, urgent, later], now)
    assert [t.title for t in got] == ["later", "late", "urgent", "urgent-undated", "normal"]
