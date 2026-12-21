from datetime import datetime, timedelta

from planner.durations import parse_duration
from planner.model import Task


def test_both():
    t = Task(1, "x", datetime(2026, 1, 2, 9, 0) + timedelta(seconds=parse_duration("1h30m")))
    assert str(t) == "[ ] x (due 2026-01-02 10:30)"
