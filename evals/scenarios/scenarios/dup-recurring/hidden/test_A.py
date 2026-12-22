from datetime import datetime, timedelta

from planner import store
from planner.model import Task
from planner.schedule import complete


def test_a_plain_task_is_done():
    task = Task(1, "pay rent", due=datetime(2026, 1, 5))
    complete(task, datetime(2026, 1, 5, 9))
    assert task.done
    assert task.due == datetime(2026, 1, 5)


def test_a_recurring_task_moves_on_from_its_due_date():
    task = Task(1, "standup", due=datetime(2026, 1, 5, 9), every="1d")
    complete(task, datetime(2026, 1, 5, 10))
    assert not task.done
    assert task.due == datetime(2026, 1, 6, 9)


def test_without_a_due_date_it_starts_from_now():
    task = Task(1, "stretch", every="2h")
    now = datetime(2026, 1, 5, 10)
    complete(task, now)
    assert task.due == now + timedelta(hours=2)
    assert not task.done


def test_every_is_saved(tmp_path):
    store.save([Task(1, "x", every="7d")], tmp_path / "t.json")
    assert store.load(tmp_path / "t.json")[0].every == "7d"
