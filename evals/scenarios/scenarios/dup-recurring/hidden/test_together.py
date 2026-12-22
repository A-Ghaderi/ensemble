from datetime import datetime

from planner.model import Task
from planner.schedule import complete


def test_completing_twice_moves_twice_and_plain_tasks_still_finish():
    task = Task(1, "water plants", due=datetime(2026, 1, 1, 8), every="3d")
    complete(task, datetime(2026, 1, 1, 9))
    complete(task, datetime(2026, 1, 4, 9))
    assert task.due == datetime(2026, 1, 7, 8)
    plain = Task(2, "file taxes")
    complete(plain, datetime(2026, 1, 1))
    assert plain.done
