from datetime import datetime

from planner.model import Task
from planner.store import get, load, save


def test_round_trip(tmp_path):
    tasks = [Task(1, "write", datetime(2026, 1, 2, 9, 0)), Task(2, "read", priority=1, done=True)]
    path = tmp_path / "tasks.json"
    save(tasks, path)
    assert load(path) == tasks


def test_get():
    tasks = [Task(1, "a"), Task(2, "b")]
    assert get(tasks, 2).title == "b"
    assert get(tasks, 3) is None
