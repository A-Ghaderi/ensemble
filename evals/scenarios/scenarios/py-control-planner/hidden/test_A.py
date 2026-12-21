from datetime import datetime

from planner.model import Task


def test_str():
    assert str(Task(1, "write", datetime(2026, 1, 2, 9, 0))) == "[ ] write (due 2026-01-02 09:00)"
    assert str(Task(2, "read", done=True)) == "[x] read"
