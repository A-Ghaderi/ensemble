from datetime import datetime

from planner import store
from planner.model import Task
from planner.schedule import complete


def test_recurring(tmp_path):
    task = Task(1, "review", due=datetime(2026, 1, 5, 9), every="7d")
    complete(task, datetime(2026, 1, 5, 10))
    assert (task.done, task.due) == (False, datetime(2026, 1, 12, 9))
    store.save([task], tmp_path / "t.json")
    assert store.load(tmp_path / "t.json")[0].every == "7d"
